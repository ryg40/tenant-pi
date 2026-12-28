"""The WebSocket of a chat page of servr, with a fake chat bridge on the PATH of the server: a refused handshake starts
no bridge; a line above the limit ends the bridge and goes to no page; the bridge ends when its socket ends; a fifth
socket is refused and a closed one frees its place; a frame that names a length above the limit closes the socket and
reaches no bridge; a Close frame with a payload of one byte, and a 64-bit length with its highest bit set, get the
close code 1002; a frame that is no command
reaches no bridge; a socket whose login session ends closes at the next ping, and a command after the end reaches no
bridge. The list page answers also when the list of the bridge never ends. The serve host of `tailscale serve` admits
only the owner login and the exact https origin, and a loopback host with a forged login gains nothing. After the
Close frame of the page, no waiting command reaches the bridge. The thread page turns HTML in the text of a message
into text, not into an
element."""
import base64
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from packages.servr.server.artifactr_store import CHAT_PWA_DEFAULTS
from tests.servr_test_support import CLOSE, TEXT, WS_GUID, Client, FakeRailProducer, _ws_unmasked, masked_text
from tests.test_servr import Scratch, free_port, health_pid, request, serve_headers, signed
from tests.test_servr_contract import start_with_app
from tests.test_servr_last_result import SERVER_DIR as LAST_RESULT_SERVER_DIR, FakeClock, elements_by_id
from tests.test_servr_login import cookie_of, log_in, stored_key
from tests.test_servr_walkr import server_modules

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
        for name in ('starts', 'lines', 'ends', 'lists'):
            (tools / name).touch()
        program = tools / 'herdr-chat-bridge'
        program.write_text(f'#!{sys.executable}\n' + FAKE.read_text())
        program.chmod(0o755)
        self.tools = tools
        self.scratch.env['PATH'] = f'{tools}:' + self.scratch.env['PATH']
        # A public origin (packages/servr/README.md, "A public origin for the server"): its host is a public request.
        self.public_name = '.'.join(('servr', 'example', 'org'))
        self.scratch.servr_ok('setup', '--public-origin', 'https://' + self.public_name)
        self.scratch.servr_ok('start')
        self.session = ('Cookie', cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1]))
        self.origin = ('Origin', f'http://127.0.0.1:{self.port}')

    def client(self, address, *headers, host=None, unix=None):
        client = Client(self.port, address, headers or (self.session, self.origin), host, unix=unix)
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
        # On the public origin, a handshake with a session passes only with the exact public origin.
        public = 'https://' + self.public_name
        for origin in (self.origin[1], 'http://' + self.public_name, public + ':8443'):
            with self.subTest(public_host_origin=origin):
                self.assertEqual(403, self.client('t1', self.session, ('Origin', origin), host=self.public_name).status)
        self.open('t1')
        self.assertEqual(1, len(self.starts()))
        client = self.client('t1', self.session, ('Origin', public), host=self.public_name)
        self.assertEqual(101, client.status)
        self.assertEqual(['servr.hello', 'hello'], [frame['type'] for frame in client.texts(2)])
        self.assertEqual(2, len(self.starts()))

    def serve_host(self, host=None, login='owner-login', restart=True):
        """Turn on the serve host of `tailscale serve` (README, "The serve host of tailscale serve"): (host, login).
        With `restart`, servr starts again, so that it listens on the Unix socket of the serve host."""
        host = host or '.'.join(('servr-pwa', 'tail0', 'ts', 'net'))
        path = self.scratch.home / '.config/tenant-servr/config.json'
        path.write_text(json.dumps({**json.loads(path.read_text()), 'tailnetServeHost': host,
                                    'tailnetOwnerLogin': login}))
        if restart:
            self.scratch.servr_ok('off')
            self.scratch.servr_ok('start')
            self.session = ('Cookie', cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1]))
        return host, login

    def test_the_serve_host_admits_only_the_owner_login_and_the_exact_https_origin(self):
        host, login = self.serve_host()
        unix = self.scratch.socket
        owner, other = ('Tailscale-User-Login', login), ('Tailscale-User-Login', login + 'x')
        # TCP refuses the serve host, also with the owner login: only the Unix socket admits it.
        self.assertEqual(403, request(self.port, '/chat/t/t1', host=host, headers=dict([owner]), token=False)[0])
        # TCP reads no X-Forwarded-Host: with a loopback Host, it stays a local request with no session (to /login).
        self.assertEqual(303, request(self.port, '/chat/t/t1', headers={'X-Forwarded-Host': host, **dict([owner])},
                                      token=False)[0])
        for expected, path, headers in ((200, '/chat/t/t1', [owner]), (403, '/chat/t/t1', []),
                                        (403, '/chat/t/t1', [other]), (404, '/artifactr', [owner])):
            with self.subTest(path=path, headers=headers):
                status, _, _ = request(self.port, path, host=host, headers=dict(headers), token=False, unix=unix)
                self.assertEqual(expected, status)
        origin = ('Origin', 'https://' + host)
        self.assertEqual(403, self.client('t1', owner, origin, host=host).status)
        for headers in ((origin,), (other, origin), (owner, ('Origin', 'http://' + host)), (owner, self.origin),
                        (owner,), (owner, origin, ('Sec-Fetch-Site', 'cross-site'))):
            with self.subTest(socket=headers):
                self.assertEqual(403, self.client('t1', *headers, host=host, unix=unix).status)
        self.assertEqual([], self.starts())
        client = self.client('t1', owner, origin, host=host, unix=unix)
        self.assertEqual(101, client.status)
        self.wait(self.starts)
        # Changing the owner login key closes the open socket and stops any command from reaching the bridge.
        self.serve_host(host, login + 'x', restart=False)
        client.send(b'{"type":"prompt.send","id":"s1","text":"hi"}')
        frames = client.texts()
        self.assertIsNone(client.frame())
        self.assertTrue(frames)
        self.assertEqual(('servr.closed', 'session_end'), (frames[-1]['type'], frames[-1]['reason']))
        for pid in self.starts():
            self.wait(lambda: gone(pid))
        self.assertEqual([], self.lines())
        # Conflict: when publicOrigin names the same host as tailnetServeHost, every request for that host is refused.
        self.serve_host(host, login, restart=False)
        self.scratch.servr_ok('off')
        self.scratch.servr_ok('setup', '--public-origin', 'https://' + host)
        self.scratch.servr_ok('start')
        before = self.starts()
        for path, headers in (('/login', []), ('/chat/t/t1', [owner])):
            with self.subTest(conflict_path=path):
                self.assertEqual(403, request(self.port, path, host=host, headers=dict(headers), token=False)[0])
        self.assertEqual(403, self.client('t1', owner, origin, host=host).status)
        # A config read failure after a conflict keeps the conflicting host refused.
        (self.scratch.home / '.config/tenant-servr/config.json').write_text('{')
        self.assertEqual(403, request(self.port, '/login', host=host, token=False)[0])
        self.assertEqual(before, self.starts())

    def read_error(self, client, seconds=5.0):
        end = time.monotonic() + seconds
        previous = client.sock.gettimeout()
        try:
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    self.fail('expected servr.error within timeout')
                client.sock.settimeout(left)
                frame = client.frame()
                self.assertIsNotNone(frame, 'socket closed before servr.error')
                if frame[0] == TEXT:
                    msg = json.loads(frame[1])
                    if msg.get('type') == 'servr.error':
                        return msg
        finally:
            client.sock.settimeout(previous)

    def test_a_tailnet_socket_forwards_turn_stop_and_prompt_send_to_the_bridge(self):
        host, login = self.serve_host()
        owner, origin = ('Tailscale-User-Login', login), ('Origin', 'https://' + host)
        client = self.client('t1', owner, origin, host=host, unix=self.scratch.socket)
        self.assertEqual(101, client.status)
        self.wait(self.starts)
        stop = b'{"type":"turn.stop","id":"s1"}'
        prompt = b'{"type":"prompt.send","id":"p1","text":"hi"}'
        client.send(stop)
        client.send(prompt)
        self.wait(lambda: len(self.lines()) == 2)
        self.assertEqual([stop, prompt], self.lines())

    def test_a_tailnet_socket_forwards_question_answer_and_refuses_malformed_or_oversized(self):
        host, login = self.serve_host()
        owner, origin = ('Tailscale-User-Login', login), ('Origin', 'https://' + host)
        client = self.client('t1', owner, origin, host=host, unix=self.scratch.socket)
        self.assertEqual(101, client.status)
        self.wait(self.starts)
        oversized_answers = [
            {'question_index': i, 'selected': [f'{i}-{j}-' + 'x' * 900 for j in range(3)]}
            for i in range(7)
        ]
        bad_frames = (
            # Bad shape: custom_text is refused by servr and the bridge.
            b'{"type":"question.answer","id":"q1","item":"tool1","answers":[{"question_index":0,"selected":["A"],"custom_text":"hi"}]}',
            # Unpaired surrogate: must return servr.error and keep the socket open.
            b'{"type":"question.answer","id":"q2","item":"tool1","answers":[{"question_index":0,"selected":["\\ud800"]}]}',
            # Frame over 16 KiB cap.
            json.dumps({'type': 'question.answer', 'id': 'q3', 'item': 'tool1', 'answers': oversized_answers},
                       separators=(',', ':')).encode('utf-8'),
        )
        for bad in bad_frames:
            with self.subTest(bad_len=len(bad)):
                client.send(bad)
                err = self.read_error(client)
                self.assertEqual(('servr.error', 'not_a_command'), (err['type'], err.get('reason')))
        self.assertEqual([], self.lines())
        good_multi = (b'{"type":"question.answer","id":"a2","item":"tool2","answers":['
                      b'{"question_index":0,"selected":["Red"]},'
                      b'{"question_index":1,"selected":["Cache","Tracing"]}]}')
        client.send(good_multi)
        self.wait(lambda: len(self.lines()) == 1)
        self.assertEqual([good_multi], self.lines())
        # On publicOrigin, question.answer is refused (pre-S3b command set).
        pub = self.client('t1', self.session, ('Origin', 'https://' + self.public_name), host=self.public_name)
        self.assertEqual(101, pub.status)
        pub.send(good_multi)
        pub_err = self.read_error(pub)
        self.assertEqual(('servr.error', 'not_a_command'), (pub_err['type'], pub_err.get('reason')))
        self.assertEqual([good_multi], self.lines())

    def test_request_respond_allowed_on_tailnet_and_local_refused_on_public_and_invalid(self):
        host, login = self.serve_host()
        owner, origin = ('Tailscale-User-Login', login), ('Origin', 'https://' + host)
        tail = self.client('t1', owner, origin, host=host, unix=self.scratch.socket)
        self.assertEqual(101, tail.status)
        self.wait(self.starts)
        base = {'v': 1, 'type': 'request.respond', 'id': 'r1', 'request_id': 'req_abc123',
                'session': '535505c2-34f5-4d10-bafa-b995890d72c7', 'decision': 'accept'}
        oversized = (json.dumps(base, separators=(',', ':'))[:-1] + ' ' * 16400 + '}').encode('utf-8')
        bad_frames = (
            json.dumps({**base, 'extra': 1}, separators=(',', ':')).encode('utf-8'),
            json.dumps({**base, 'decision': 'allow'}, separators=(',', ':')).encode('utf-8'),
            json.dumps({**base, 'v': True}, separators=(',', ':')).encode('utf-8'),
            oversized,
        )
        for bad in bad_frames:
            tail.send(bad)
            err = self.read_error(tail)
            self.assertEqual(('servr.error', 'not_a_command'), (err['type'], err.get('reason')))
        self.assertEqual([], self.lines())
        good_tail = json.dumps(base, separators=(',', ':')).encode('utf-8')
        tail.send(good_tail)
        self.wait(lambda: len(self.lines()) == 1)
        self.assertEqual([good_tail], self.lines())
        local = self.open('t1')
        good_local = json.dumps({**base, 'id': 'r2', 'decision': 'decline'}, separators=(',', ':')).encode('utf-8')
        local.send(good_local)
        self.wait(lambda: len(self.lines()) == 2)
        self.assertEqual([good_tail, good_local], self.lines())
        pub = self.client('t1', self.session, ('Origin', 'https://' + self.public_name), host=self.public_name)
        self.assertEqual(101, pub.status)
        pub.send(good_tail)
        pub_err = self.read_error(pub)
        self.assertEqual(('servr.error', 'not_a_command'), (pub_err['type'], pub_err.get('reason')))
        self.assertEqual([good_tail, good_local], self.lines())

    def test_request_respond_with_answers_checks_bounds_and_control_characters_and_stays_off_public(self):
        host, login = self.serve_host()
        tail = self.client('t1', ('Tailscale-User-Login', login), ('Origin', 'https://' + host), host=host,
                           unix=self.scratch.socket)
        self.assertEqual(101, tail.status)
        self.wait(self.starts)
        fixture = Path(__file__).with_name('fixtures') / 'chat-requests' / 'request-respond-question.json'
        good = fixture.read_bytes().rstrip(b'\n')
        base = json.loads(good)

        def typed(value, selected=()):
            return {**base, 'answers': [{'question_index': 0, 'selected': list(selected), 'custom_text': value}]}
        for bad in (typed(''), typed('\t\n \ufeff'), typed('x' * 2001), typed('x\x7f'), typed('x\ud800'),
                    typed('red \x1b[31m text'), typed(None, ['B\x9b'])):
            with self.subTest(answers=bad['answers']):
                tail.send(json.dumps(bad, separators=(',', ':')).encode('utf-8'))
                err = self.read_error(tail)
                self.assertEqual(('servr.error', 'not_a_command'), (err['type'], err.get('reason')))
        self.assertEqual([], self.lines())
        boundary = json.dumps(typed('a' * 1997 + '\t\n\U00010000')).encode()
        tail.send(good)
        tail.send(boundary)
        self.wait(lambda: boundary in self.lines())
        self.assertEqual([good, boundary], self.lines())
        pub = self.client('t1', self.session, ('Origin', 'https://' + self.public_name), host=self.public_name)
        self.assertEqual(101, pub.status)
        pub.send(good)
        pub_err = self.read_error(pub)
        self.assertEqual(('servr.error', 'not_a_command'), (pub_err['type'], pub_err.get('reason')))
        self.assertEqual([good, boundary], self.lines())

    def test_a_file_that_is_not_a_socket_at_the_socket_path_stays_and_tcp_serves(self):
        self.scratch.socket.write_text('keep')
        host, login = self.serve_host()
        self.assertEqual('keep', self.scratch.socket.read_text())
        self.assertEqual(200, request(self.port, '/healthz')[0])
        self.assertEqual(403, request(self.port, '/chat/t/t1', host=host, headers={'Tailscale-User-Login': login},
                                      token=False)[0])

    def test_a_loopback_host_with_a_forged_tailscale_login_gains_nothing(self):
        _, login = self.serve_host()
        forged = ('Tailscale-User-Login', login)
        status, _, _ = request(self.port, '/chat/t/t1', headers=dict([forged]), token=False)
        self.assertEqual(303, status)
        self.assertEqual(401, self.client('t1', forged, self.origin).status)
        self.assertEqual([], self.starts())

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

    def test_a_failed_bridge_gives_one_log_line_with_no_control_characters(self):
        self.client('fails')
        log = self.scratch.state.with_name('server.log')
        marked = lambda: [line for line in log.read_text(errors='replace').splitlines() if 'bridge-marker' in line]
        self.wait(marked)
        time.sleep(0.3)
        self.assertEqual(1, len(marked()))
        self.assertIsNone(re.search(r'[\x00-\x1f\x7f-\x9f]', marked()[0]))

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

    def _open_turn_session(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
            import websocket
        page, sock = socket.socketpair()
        read_end, write_end = os.pipe()
        output, writer = os.pipe()
        for end in (page, sock):
            self.addCleanup(end.close)
        for fd in (read_end, writer):
            self.addCleanup(os.close, fd)
        sock.setblocking(False)
        child = types.SimpleNamespace(stdin=open(write_end, 'wb', buffering=0), stdout=open(output, 'rb', buffering=0),
                                      poll=lambda: None)
        self.addCleanup(child.stdin.close)
        self.addCleanup(child.stdout.close)
        logs = []
        session = chat_front.Session('t2hn', chat_front.Chats(log=logs.append), lambda: True,
                                     commands=chat_front.TAILNET_COMMANDS, route='tailnet')
        session.ws, session.child = websocket.WebSocket(sock, b'', chat_front.FRAME_BYTES), child
        session.every, session.pong_at = chat_front.PING_SECONDS, time.monotonic()
        session.ping_at = session.pong_at + session.every
        return page, read_end, session, logs

    def test_each_question_answer_in_the_pipe_of_the_bridge_logs_its_pane_a_safe_item_and_the_route(self):
        page, read_end, session, logs = self._open_turn_session()
        stray = 'tool:x\nchat: t9: forged line'
        for item, label in (('tool:toolu_017st3', 'Ship the secret plan'), (stray, 'Deny the other plan')):
            payload = json.dumps({'type': 'question.answer', 'id': 'q-' + label, 'item': item,
                                  'answers': [{'question_index': 0, 'selected': [label]}]}).encode()
            page.sendall(masked_text(payload))
            session.turn()
        sent = os.read(read_end, 65536)
        self.assertEqual(2, sent.count(b'\n'))
        digest = hashlib.sha256(stray.encode()).hexdigest()[:12]
        self.assertEqual(2, len(logs))
        for part in ('t2hn', 'tool:toolu_017st3', 'tailnet'):
            self.assertIn(part, logs[0])
        for part in ('t2hn', f'sha256:{digest}', 'tailnet'):
            self.assertIn(part, logs[1])
        for line in logs:
            for part in ('plan', 'forged', '\n', '\r'):
                self.assertNotIn(part, line)

    def test_forwarded_request_respond_logs_pane_safe_request_id_and_route_without_decision(self):
        page, read_end, session, logs = self._open_turn_session()
        for idx, decision in enumerate(('accept', 'decline'), 1):
            payload = json.dumps({
                'v': 1, 'type': 'request.respond', 'id': f'cmd-{idx}', 'request_id': f'req_7bf5731c_{idx}',
                'session': '535505c2-34f5-4d10-bafa-b995890d72c7', 'decision': decision,
            }).encode()
            page.sendall(masked_text(payload))
            session.turn()
        self.assertEqual(2, os.read(read_end, 65536).count(b'\n'))
        self.assertEqual(2, len(logs))
        for idx, line in enumerate(logs, 1):
            for part in ('t2hn', f'req_7bf5731c_{idx}', 'tailnet'):
                self.assertIn(part, line)
            for forbidden in ('accept', 'decline', '\n', '\r'):
                self.assertNotIn(forbidden, line)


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


class ChatThemeTests(unittest.TestCase):
    SCRIPT = """
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const code = readFileSync(process.argv[1], "utf8");
// The first theme of a page on a dark device, with this saved value, or its theme after this storage event.
const firstTheme = (saved, event) => {
  const root = { dataset: {}, style: { setProperty() {} } };
  const context = {
    document: {
      documentElement: root, querySelectorAll: () => [], addEventListener() {}, dispatchEvent() {},
    },
    localStorage: { getItem: (key) => (key === "chatr:theme" ? saved : null) },
    matchMedia: () => ({ matches: true, addEventListener() {} }),
    addEventListener: (type, run) => { if (type === "storage") context.send = run; },
    CustomEvent: class {}, innerHeight: 800,
  };
  context.window = context;
  vm.runInNewContext(code, context);
  if (event) context.send(event);
  return [root.dataset.theme, root.dataset.themeChoice];
};
assert.deepEqual(firstTheme(null), ["torch-light", "torch-light"]);
assert.deepEqual(firstTheme("unknown"), ["torch-light", "torch-light"]);
assert.deepEqual(firstTheme("statue-light"), ["statue-light", "statue-light"]);
assert.deepEqual(firstTheme("auto"), ["statue-dark", "auto"]);
// The browser refused to save the choice: the value of the event counts.
assert.deepEqual(firstTheme(null, { key: "chatr:theme", newValue: "auto" }), ["statue-dark", "auto"]);
assert.equal(firstTheme("day", { key: "chatr:theme", newValue: "auto", isTrusted: true })[1], "day"); // late, other tab
"""

    def test_a_dark_device_starts_in_torch_light_and_a_saved_choice_wins(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.SCRIPT, str(WEB / 'chat-theme.js')],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stderr)


class OwnerRailProxyTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Scratch(self)
        self.port = self.scratch.port
        self.surface_id = 'owner-tasks:t1'
        self.choose_context = {
            'targetCoordinator': 't1',
            'targetLabel': 'A',
            'targetRevision': 'r1',
            'optionId': 'o1',
        }
        self.confirm_context = {
            'targetCoordinator': 't1',
            'targetLabel': 'A',
            'targetRevision': 'r1',
            'answerVersion': '1',
        }
        self.other_context = {
            'targetCoordinator': 't1',
            'targetLabel': 'A',
            'targetRevision': 'r1',
            'other_A': {'@path': '/rows/A/other'},
        }
        self.toggle_context = {
            'targetCoordinator': 't1',
            'targetLabel': 'A',
            'targetRevision': 'r1',
        }
        self.initial = [{
            'version': '1.0',
            'createSurface': {
                'surfaceId': self.surface_id,
                'catalogId': 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
                'components': [
                    {'id': 'root', 'component': 'Column', 'children': ['hdr', 'answer_1_1', 'confirm_1', 'use_text_A', 'toggle_A']},
                    {'id': 'hdr', 'component': 'Text', 'text': 'v0'},
                    {'id': 'answer_1_1_lbl', 'component': 'Text', 'text': 'Option 1'},
                    {
                        'id': 'answer_1_1',
                        'component': 'Button',
                        'child': 'answer_1_1_lbl',
                        'variant': 'default',
                        'action': {'event': {'name': 'choose', 'context': self.choose_context}},
                    },
                    {'id': 'lbl_confirm', 'component': 'Text', 'text': 'Confirm'},
                    {
                        'id': 'confirm_1',
                        'component': 'Button',
                        'child': 'lbl_confirm',
                        'variant': 'primary',
                        'action': {'event': {'name': 'confirm', 'context': self.confirm_context}},
                    },
                    {'id': 'lbl_use_text', 'component': 'Text', 'text': 'Use text'},
                    {
                        'id': 'use_text_A',
                        'component': 'Button',
                        'child': 'lbl_use_text',
                        'variant': 'default',
                        'action': {'event': {'name': 'other', 'context': self.other_context}},
                    },
                    {'id': 'lbl_toggle', 'component': 'Text', 'text': 'Toggle'},
                    {
                        'id': 'toggle_A',
                        'component': 'Button',
                        'child': 'lbl_toggle',
                        'variant': 'default',
                        'action': {'event': {'name': 'toggle', 'context': self.toggle_context}},
                    },
                ],
                'dataModel': {'rows': {'A': {'other': ''}}},
            },
        }]
        self.producer = FakeRailProducer(self.initial)
        self.addCleanup(self.producer.close)
        self.public_name = '.'.join(('servr', 'example', 'org'))
        self.host = '.'.join(('servr-rail', 'tail0', 'ts', 'net'))
        self.login = 'owner-login'
        self.scratch.servr_ok('setup', '--public-origin', 'https://' + self.public_name)
        cfg = self.scratch.home / '.config/tenant-servr/config.json'
        cfg.write_text(json.dumps({
            **json.loads(cfg.read_text()),
            'tailnetServeHost': self.host,
            'tailnetOwnerLogin': self.login,
            'ownerRailUpstream': f'ws://127.0.0.1:{self.producer.port}/a2ui',
        }))
        self.scratch.servr_ok('start')
        self.session = ('Cookie', cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1]))
        self.origin = ('Origin', f'http://127.0.0.1:{self.port}')
        self.public_origin = ('Origin', 'https://' + self.public_name)
        self.owner = ('Tailscale-User-Login', self.login)
        self.tailnet_origin = ('Origin', 'https://' + self.host)

    def rail_client(self, *headers, host=None):
        # The serve host goes to its Unix socket: the TCP listener refuses it.
        client = Client(self.port, '', headers or (self.session, self.origin), host=host, path='/chat/rail/ws',
                        unix=self.scratch.socket if host == self.host else None)
        self.addCleanup(client.close)
        return client

    def read_until(self, client, predicate, limit=12):
        found = []
        for _ in range(limit):
            frame = client.frame()
            self.assertIsNotNone(frame)
            if frame[0] == TEXT:
                obj = json.loads(frame[1])
                found.append(obj)
                if predicate(obj):
                    return found
        self.fail(f'expected frame not seen in {found}')

    def wait(self, check, seconds=10):
        end = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), end, 'the event did not come')
            time.sleep(0.05)

    def test_owner_rail_requires_admission_and_streams_surfaces_including_late_joiner(self):
        foreign = ('Origin', 'http://' + 'example' + '.invalid')
        other_login = ('Tailscale-User-Login', self.login + 'x')
        token = next(iter(signed(self.port, {}).items()))
        for expected, headers, host in (
            (401, (self.origin,), None),
            (401, (token, self.origin), None),
            (403, (self.session, foreign), None),
            (403, (self.tailnet_origin,), self.host),
            (403, (other_login, self.tailnet_origin), self.host),
            (403, (self.owner, self.origin), self.host),
            (403, (self.owner, self.tailnet_origin, ('Sec-Fetch-Site', 'cross-site')), self.host),
            (404, (self.session, self.public_origin), self.public_name),
        ):
            with self.subTest(expected=expected, host=host):
                self.assertEqual(expected, self.rail_client(*headers, host=host).status)
        self.assertEqual(0, self.producer.connects)
        first = self.rail_client(self.owner, self.tailnet_origin, host=self.host)
        self.assertEqual(101, first.status)
        frames = self.read_until(first, lambda msg: isinstance(msg, list) and 'createSurface' in msg[0])
        self.assertEqual('servr.hello', frames[0]['type'])
        self.assertEqual(self.surface_id, frames[-1][0]['createSurface']['surfaceId'])
        for step in range(1, 6):
            update = [
                {'version': '1.0', 'updateComponents': {'surfaceId': self.surface_id, 'components': [{'id': 'hdr', 'component': 'Text', 'text': f'v{step}'}]}},
                {'version': '1.0', 'updateDataModel': {'surfaceId': self.surface_id, 'path': '', 'value': {'rows': {'A': {'other': f'draft-{step}'}}}}},
            ]
            self.producer.broadcast(update)
            self.read_until(first, lambda msg, expected=f'draft-{step}': isinstance(msg, list) and any(
                'updateDataModel' in item and item['updateDataModel']['value']['rows']['A']['other'] == expected
                for item in msg
            ))
        late = self.rail_client(self.session, self.origin)
        self.assertEqual(101, late.status)
        replay_frames = []
        messages = []
        for _ in range(20):
            frame = late.frame()
            self.assertIsNotNone(frame)
            if frame[0] != TEXT:
                continue
            obj = json.loads(frame[1])
            if isinstance(obj, list):
                replay_frames.append((obj, frame[1]))
                messages.extend(obj)
            elif isinstance(obj, dict) and any(k in obj for k in ('createSurface', 'updateComponents', 'updateDataModel')):
                replay_frames.append(([obj], frame[1]))
                messages.append(obj)
            if any('updateDataModel' in m and m['updateDataModel']['value']['rows']['A']['other'] == 'draft-5'
                   for m in messages):
                break
        # 1 create + 5 two-message updates = 11 messages: must stay split into valid A2UI batches (<=8 messages each).
        self.assertTrue(replay_frames)
        for batch, raw_bytes in replay_frames:
            self.assertGreaterEqual(len(batch), 1)
            self.assertLessEqual(len(batch), 8)
            self.assertLessEqual(len(raw_bytes), 64 * 1024)
            comp_count = sum(
                len((m.get('createSurface') or m.get('updateComponents') or {}).get('components') or [])
                for m in batch
            )
            self.assertLessEqual(comp_count, 200)
        kinds = [next(k for k in ('createSurface', 'updateComponents', 'updateDataModel') if k in m) for m in messages]
        self.assertEqual('createSurface', kinds[0])
        drafts = [m['updateDataModel']['value']['rows']['A']['other'] for m in messages if 'updateDataModel' in m]
        self.assertEqual([f'draft-{i}' for i in range(1, 6)], drafts)
        created = next(m['createSurface'] for m in messages if 'createSurface' in m)
        self.assertEqual(self.surface_id, created['surfaceId'])
        a2ui_js = Path(__file__).resolve().parents[1] / 'packages/walkr/src/a2ui.js'
        if not shutil.which('node') or not a2ui_js.is_file():
            self.skipTest('node or packages/walkr/src/a2ui.js is missing')
        check_script = (
            'import { pathToFileURL } from "node:url";\n'
            'import { readFileSync } from "node:fs";\n'
            'const { checkA2uiMessages } = await import(pathToFileURL(process.argv[1]).href);\n'
            'const frames = JSON.parse(readFileSync(0, "utf8"));\n'
            'const known = new Map();\n'
            'for (const batch of frames) {\n'
            '  const res = checkA2uiMessages(batch, known);\n'
            '  if (!res.ok) { process.stderr.write(res.error); process.exit(1); }\n'
            '  for (const m of res.messages) {\n'
            '    if (m.createSurface) {\n'
            '      const b = m.createSurface;\n'
            '      known.set(b.surfaceId, { components: new Map((b.components ?? []).map((c) => [c.id, c])), data: structuredClone(b.dataModel ?? {}) });\n'
            '    } else if (m.deleteSurface) {\n'
            '      known.delete(m.deleteSurface.surfaceId);\n'
            '    } else if (m.updateComponents) {\n'
            '      const st = known.get(m.updateComponents.surfaceId);\n'
            '      for (const c of m.updateComponents.components) st.components.set(c.id, c);\n'
            '    } else if (m.updateDataModel) {\n'
            '      const st = known.get(m.updateDataModel.surfaceId);\n'
            '      if ((m.updateDataModel.path ?? "") === "") st.data = structuredClone(m.updateDataModel.value ?? {});\n'
            '    }\n'
            '  }\n'
            '}\n'
        )
        res = subprocess.run(
            ['node', '--input-type=module', '-e', check_script, str(a2ui_js)],
            input=json.dumps([batch for batch, _ in replay_frames]),
            text=True, capture_output=True,
        )
        self.assertEqual(0, res.returncode, res.stderr)

    def test_owner_rail_drops_invalid_and_oversized_actions_and_forwards_valid_button_action(self):
        client = self.rail_client(self.owner, self.tailnet_origin, host=self.host)
        self.assertEqual(101, client.status)
        self.read_until(client, lambda msg: isinstance(msg, list) and 'createSurface' in msg[0])
        base_action = {
            'name': 'choose',
            'surfaceId': self.surface_id,
            'sourceComponentId': 'answer_1_1',
            'timestamp': '2026-12-05T00:00:00Z',
            'context': dict(self.choose_context),
        }
        invalid_frames = [
            {'version': '1.0', 'action': {**base_action, 'surfaceId': 'other:t1'}},
            {'version': '1.0', 'action': {**base_action, 'sourceComponentId': 'answer_1_2'}},
            {'version': '1.0', 'action': base_action, 'extra': True},
            # Wrong bound key from another Button (use_text_A's bound other_A sent on Toggle).
            {'version': '1.0', 'action': {
                'name': 'toggle', 'surfaceId': self.surface_id, 'sourceComponentId': 'toggle_A',
                'timestamp': '2026-12-05T00:00:00Z', 'context': {**self.toggle_context, 'other_A': 'from-use-text'},
            }},
            {'version': '1.0', 'action': {**base_action, 'context': {**base_action['context'], 'optionId': 'o2'}}},
            {'version': '1.0', 'action': {**base_action, 'context': {**base_action['context'], 'targetRevision': 'r2'}}},
            {'version': '1.0', 'action': {**base_action, 'context': {'targetCoordinator': 't1', 'targetLabel': 'A', 'optionId': 'o1'}}},
            # Mismatched event name reusing use_text_A for Toggle.
            {'version': '1.0', 'action': {
                'name': 'toggle', 'surfaceId': self.surface_id, 'sourceComponentId': 'use_text_A',
                'timestamp': '2026-12-05T00:00:00Z', 'context': {**self.toggle_context, 'other_A': 'wrong-event'},
            }},
        ]
        for frame in invalid_frames:
            client.send(json.dumps(frame).encode('utf-8'))
        # Duplicate JSON key at any level must be refused.
        dup_key = (
            '{"version":"1.0","action":{"name":"choose","surfaceId":"owner-tasks:t1",'
            '"sourceComponentId":"answer_1_1","timestamp":"2026-12-05T00:00:00Z",'
            '"context":{"targetCoordinator":"t1","targetLabel":"A","targetRevision":"r1",'
            '"optionId":"o2","optionId":"o1"}}}'
        )
        client.send(dup_key.encode('utf-8'))
        valid_choose = {'version': '1.0', 'action': base_action}
        valid_confirm = {
            'version': '1.0',
            'action': {
                'name': 'confirm',
                'surfaceId': self.surface_id,
                'sourceComponentId': 'confirm_1',
                'timestamp': '2026-12-05T00:00:01Z',
                'context': dict(self.confirm_context),
            },
        }
        valid_other = {
            'version': '1.0',
            'action': {
                'name': 'other',
                'surfaceId': self.surface_id,
                'sourceComponentId': 'use_text_A',
                'timestamp': '2026-12-05T00:00:02Z',
                'context': {
                    'targetCoordinator': 't1',
                    'targetLabel': 'A',
                    'targetRevision': 'r1',
                    'other_A': 'private-draft-marker',
                },
            },
        }
        for valid in (valid_choose, valid_confirm, valid_other):
            client.send(json.dumps(valid).encode('utf-8'))
        self.wait(lambda: len(self.producer.received) >= 3)
        # An oversized frame (>16 KiB) closes the socket and never reaches the fake producer.
        big = self.rail_client(self.session, self.origin)
        self.assertEqual(101, big.status)
        self.read_until(big, lambda msg: isinstance(msg, list) and 'createSurface' in msg[0])
        oversized = json.dumps({
            'version': '1.0',
            'action': {
                'name': 'other',
                'surfaceId': self.surface_id,
                'sourceComponentId': 'use_text_A',
                'timestamp': '2026-12-05T00:00:03Z',
                'context': {
                    'targetCoordinator': 't1',
                    'targetLabel': 'A',
                    'targetRevision': 'r1',
                    'other_A': 'x' * 17000,
                },
            },
        }).encode('utf-8')
        big.send(oversized)
        self.assertEqual((CLOSE, (1009).to_bytes(2, 'big')), big.frame())
        self.assertEqual([valid_choose, valid_confirm, valid_other], [json.loads(raw) for raw in self.producer.received])
        log_text = (self.scratch.home / '.local/state/tenant-servr/server.log').read_text(encoding='utf-8')
        self.assertNotIn('private-draft-marker', log_text)

    def test_two_phone_clients_and_reconnect_use_one_upstream_socket_at_a_time(self):
        one = self.rail_client(self.owner, self.tailnet_origin, host=self.host)
        self.assertEqual(101, one.status)
        self.read_until(one, lambda msg: isinstance(msg, list) and 'createSurface' in msg[0])
        two = self.rail_client(self.session, self.origin)
        self.assertEqual(101, two.status)
        self.read_until(two, lambda msg: isinstance(msg, list) and 'createSurface' in msg[0])
        self.assertEqual(1, self.producer.peak)
        self.assertEqual(1, self.producer.active)
        self.producer.drop_all()
        for client in (one, two):
            self.read_until(client, lambda msg: isinstance(msg, dict) and msg.get('type') == 'servr.rail'
                            and msg.get('state') == 'reconnecting')
            self.read_until(client, lambda msg: isinstance(msg, dict) and msg.get('type') == 'servr.rail'
                            and msg.get('state') == 'reset')
            self.read_until(client, lambda msg: isinstance(msg, dict) and msg.get('type') == 'servr.rail'
                            and msg.get('state') == 'connected')
            self.read_until(client, lambda msg: isinstance(msg, list) and 'createSurface' in msg[0])
        self.assertEqual(1, self.producer.peak)
        self.assertEqual(1, self.producer.active)

class OwnerRailHubUnitTests(unittest.TestCase):
    def test_queued_press_is_not_sent_after_owner_login_changes(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import rail_front
            import servr_server
            import websocket as ws_mod

        class _BackpressuredSock:
            def __init__(self):
                self.block_first = True
                self.sent = bytearray()

            def send(self, data):
                if self.block_first:
                    self.block_first = False
                    raise BlockingIOError()
                self.sent += data
                return len(data)

            def shutdown(self, _how):
                pass

            def close(self):
                pass

        surface_id = 'owner-tasks:t1'
        choose_context = {
            'targetCoordinator': 't1',
            'targetLabel': 'A',
            'targetRevision': 'r1',
            'optionId': 'o1',
        }
        initial = [{
            'version': '1.0',
            'createSurface': {
                'surfaceId': surface_id,
                'catalogId': 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
                'components': [
                    {'id': 'root', 'component': 'Column', 'children': ['answer_1_1']},
                    {'id': 'answer_1_1_lbl', 'component': 'Text', 'text': 'Option 1'},
                    {
                        'id': 'answer_1_1',
                        'component': 'Button',
                        'child': 'answer_1_1_lbl',
                        'variant': 'default',
                        'action': {'event': {'name': 'choose', 'context': choose_context}},
                    },
                ],
                'dataModel': {},
            },
        }]
        host = '.'.join(('servr-rail', 'tail0', 'ts', 'net'))
        login = 'owner-login'
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg_dir = Path(tmp.name) / 'tenant-servr'
        cfg_dir.mkdir(parents=True)
        cfg = cfg_dir / 'config.json'
        cfg.write_text(json.dumps({'tailnetServeHost': host, 'tailnetOwnerLogin': login}))
        fake_server = types.SimpleNamespace(tailnet_conflict_host=None, public=None, log=lambda msg: None)
        hub = rail_front.RailHub('127.0.0.1', 1, '/a2ui', lambda msg: None)
        fake_sock = _BackpressuredSock()
        fake_ws = ws_mod.WebSocket(fake_sock, b'', rail_front.UPSTREAM_FRAME_BYTES, client=True)
        members = []

        def cleanup_hub():
            for member in members:
                hub.leave(member)
                member.close_pipes()
            fake_ws.on_before_queue = None
            fake_ws.on_after_queue = None
            hub.upstream = None
            hub.stop()

        self.addCleanup(cleanup_hub)
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': tmp.name}):
            alive_old = lambda: servr_server.tailnet_config(fake_server) == (host, login)
            session = rail_front.Session(hub, alive_old)
            members.append(session)
            hub._attach_upstream(fake_ws)
            hub.upstream = fake_ws
            with hub.lock:
                hub.clients.add(session)
                hub.upstream_connected = True
                hub._cache_frame_locked(json.dumps(initial).encode('utf-8'))
            action_obj = {
                'version': '1.0',
                'action': {
                    'name': 'choose',
                    'surfaceId': surface_id,
                    'sourceComponentId': 'answer_1_1',
                    'timestamp': '2026-12-05T00:00:00Z',
                    'context': dict(choose_context),
                },
            }
            parsed = rail_front.parse_action(json.dumps(action_obj).encode('utf-8'))
            self.assertIsNotNone(parsed)
            name, sid, src, ctx, raw = parsed
            self.assertTrue(hub.forward(session, raw, name, sid, src, ctx, alive_old))
            # First write takes zero bytes (EAGAIN): action must stay out of outbox and remain revocable.
            self.assertFalse(hub._flush_up_queue())
            self.assertEqual(b'', bytes(fake_sock.sent))
            self.assertEqual(b'', bytes(fake_ws.outbox))
            self.assertEqual(1, len(hub.up_queue))
            # Change tailnetOwnerLogin before the socket accepts bytes: the action must never be written.
            new_login = login + 'x'
            cfg.write_text(json.dumps({'tailnetServeHost': host, 'tailnetOwnerLogin': new_login}))
            self.assertFalse(hub._flush_up_queue())
            self.assertEqual(b'', bytes(fake_sock.sent))
            self.assertTrue(session.revoked)
            self.assertEqual(0, len(hub.up_queue))
            # A closed phone's queued press is also removed before upstream write, while a valid press goes through.
            alive_new = lambda: servr_server.tailnet_config(fake_server) == (host, new_login)
            leaving = rail_front.Session(hub, alive_new)
            staying = rail_front.Session(hub, alive_new)
            members.extend((leaving, staying))
            with hub.lock:
                hub.clients.add(leaving)
                hub.clients.add(staying)
            self.assertTrue(hub.forward(leaving, raw, name, sid, src, ctx, alive_new))
            hub.leave(leaving)
            self.assertEqual(0, len(hub.up_queue))
            self.assertTrue(hub.forward(staying, raw, name, sid, src, ctx, alive_new))
            self.assertFalse(hub._flush_up_queue())
            receiver = ws_mod.WebSocket(None, bytes(fake_sock.sent), rail_front.UPSTREAM_FRAME_BYTES, client=False)
            frames = list(receiver.frames())
            self.assertEqual(1, len(frames))
            self.assertEqual(ws_mod.TEXT, frames[0][0])
            self.assertEqual(action_obj, json.loads(frames[0][1].decode('utf-8')))


class OwnerRailHostLabelTests(unittest.TestCase):
    """The key ownerRailHostName: servr escapes the label into the inbox HTML, and an invalid value gives no label."""

    def setUp(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
            import servr_server
        self.chat_front, self.servr_server = chat_front, servr_server

    def slot_attrs(self, page):
        found = []

        class Slot(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if dict(attrs).get('id') == 'owner-rail-slot':
                    found.append(dict(attrs))
        Slot().feed(page)
        self.assertEqual(1, len(found))
        return found[0]

    def test_a_label_with_markup_characters_renders_escaped(self):
        label = '<b>"x" & y</b>'
        with mock.patch.object(self.servr_server, 'log') as log:
            value = self.servr_server.owner_rail_host_name({'ownerRailHostName': label})
        self.assertEqual(label, value)
        log.assert_not_called()
        page = self.chat_front.render_inbox(('ok', []), rail_enabled=True, rail_host=value)
        self.assertNotIn(label, page)
        self.assertEqual(label, self.slot_attrs(page)['data-rail-host'])

    def test_an_invalid_value_gives_no_label_and_one_log_line(self):
        for value in ('x' * 41, 'a\x07b', 'otherhost\n', '  ', 40):
            with self.subTest(value=value), mock.patch.object(self.servr_server, 'log') as log:
                self.assertIsNone(self.servr_server.owner_rail_host_name({'ownerRailHostName': value}))
                self.assertEqual(1, log.call_count)
        page = self.chat_front.render_inbox(('ok', []), rail_enabled=True, rail_host=None)
        self.assertNotIn('data-rail-host', self.slot_attrs(page))
        with mock.patch.object(self.servr_server, 'log') as log:
            self.assertIsNone(self.servr_server.owner_rail_host_name({}))
            self.assertEqual('x' * 40, self.servr_server.owner_rail_host_name({'ownerRailHostName': 'x' * 40}))
        log.assert_not_called()


class InboxKindTests(unittest.TestCase):
    """The bridge `kind` of a blocked row: `permission` and `auth` rows get no question slot, so the inbox opens no peek.
    The bridge `coordinator` of a local task row: the row shows below its coordinator, and no row is lost or misplaced."""

    def setUp(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
        self.chat_front = chat_front

    def test_only_question_and_null_rows_keep_the_question_slot(self):
        kinds = {'t1': 'question', 't2': None, 't3': 'permission', 't4': 'auth', 't5': 'other'}
        terminals = [{'address': address, 'name': address, 'machine': None, 'space': 'demo', 'agent': 'claude-code',
                      'state': 'blocked', 'kind': kind, 'chat': 'record', 'can_send': True}
                     for address, kind in kinds.items()]
        page = self.chat_front.render_inbox(('ok', terminals))
        slots = []

        class Slots(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if 'data-q-slot' in dict(attrs):
                    slots.append(dict(attrs)['data-q-slot'])
        Slots().feed(page)
        self.assertEqual(['t1', 't2', 't5'], sorted(slots))

    @staticmethod
    def row(address, role=None, coordinator=None, space='demo', state='idle', machine=None):
        return {'address': address, 'name': address, 'machine': machine, 'space': space, 'role': role,
                'coordinator': coordinator, 'agent': 'claude-code', 'state': state, 'kind': None, 'chat': 'record',
                'can_send': True}

    def blocks(self, result):
        """The rows of each block of the rendered inbox, in page order: [[(address, indented)]]."""
        blocks = []

        class Rows(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                classes = (attrs.get('class') or '').split()
                if 'space-block' in classes:
                    blocks.append([])
                elif 'pane-row' in classes:
                    blocks[-1].append((attrs.get('data-address'), 'is-linked' in classes))
        Rows().feed(self.chat_front.render_inbox(result))
        return blocks

    def addresses(self, result):
        """The addresses of each block of the rendered inbox, in page order."""
        return [[address for address, _ in block] for block in self.blocks(result)]

    def test_each_local_row_shows_one_time_for_each_coordinator_value(self):
        # A remote coordinator shows; a remote worker that names a local coordinator stays hidden.
        remote = [self.row('otherhost/t9a', 'coordinator', machine='otherhost'),
                  self.row('otherhost/t9b', 'worker', 't1', machine='otherhost')]
        base = [self.row('t1', 'coordinator'), self.row('t2', 'worker')]
        # Wrong type, junk, a worker target, a remote coordinator, the row itself, a missing address.
        values = (None, 7, ['t1'], {'address': 't1'}, '', 'junk', 't2', 'otherhost/t9a', 't3', 't99')
        missing = {key: value for key, value in self.row('t3', 'worker').items() if key != 'coordinator'}
        cases = [(f'value {value!r}', base + [self.row('t3', 'worker', value)], set()) for value in values] + [
            ('no field', base + [missing], set()),
            ('two task rows name each other', base + [self.row('t3', 'worker', 't4'), self.row('t4', 'scout', 't3')],
             set()),
            ('two coordinators name each other',
             [self.row('t1', 'coordinator', 't3'), self.row('t2', 'worker'), self.row('t3', 'coordinator', 't1')], set()),
            ('a coordinator and its task row name each other',
             [self.row('t1', 'coordinator', 't3'), self.row('t2', 'worker'), self.row('t3', 'worker', 't1')], {'t3'}),
            ('a link, and remote rows', base + [self.row('t3', 'reviewer', 't1')] + remote, {'t3'}),
        ]
        for label, terminals, linked in cases:
            with self.subTest(label):
                rows = [entry for block in self.blocks(('ok', terminals)) for entry in block]
                self.assertEqual(sorted(t['address'] for t in terminals if t['address'] != 'otherhost/t9b'),
                                 sorted(address for address, _ in rows))
                self.assertEqual(linked, {address for address, indented in rows if indented})
        # A coordinator row with a malformed address is no target: the task row that names it keeps its own block.
        for value in ('', 'junk', 't111111111111111'):
            with self.subTest(f'malformed coordinator address {value!r}'):
                terminals = [self.row(value, 'coordinator'), self.row('t3', 'worker', value, space='other')]
                self.assertCountEqual([[(value, False)], [('t3', False)]], self.blocks(('ok', terminals)))

    def test_a_blocked_task_row_puts_its_group_first_in_its_block(self):
        terminals = [self.row('t1', 'worker'), self.row('t2', 'worker', state='working'), self.row('t3', 'coordinator'),
                     self.row('t4', 'worker', 't3', state='done'), self.row('t5', 'reviewer', 't3', state='blocked')]
        self.assertEqual([['t3', 't5', 't4', 't2', 't1']], self.addresses(('ok', terminals)))

    def test_a_task_row_shows_below_its_coordinator_also_from_another_or_no_space(self):
        terminals = [self.row('t1', 'worker', space='other', state='blocked'), self.row('t2', 'coordinator'),
                     self.row('t3', 'worker', 't2', space='other', state='working'),
                     self.row('t4', 'scout', 't2', space=None), self.row('t5', 'worker', space=None)]
        # t1 and t5 stay in their own blocks; t3 and t4 share the block of their coordinator t2.
        self.assertCountEqual([['t1'], ['t2', 't3', 't4'], ['t5']],
                              [sorted(block) for block in self.addresses(('ok', terminals))])

    def test_shared_coordinator_link_fixture(self):
        raw = (Path(__file__).with_name('fixtures') / 'coordinator-link' / 'list.json').read_bytes()
        result = self.chat_front.parse_terminal_list(raw, 0)
        # t2 and t3 (no space) below t1; t4 (coordinator closed) and t5 (no role) plain; the remote worker hidden.
        blocks = self.blocks(result)
        self.assertEqual([('t1', False), ('t2', True), ('t3', True), ('t4', False), ('t5', False)], blocks[0])
        self.assertEqual([['otherhost/t2a']], [[address for address, _ in block] for block in blocks[1:]])
        # Display only: the link admits no thread of the remote worker.
        terminals = self.chat_front.Terminals(lambda _line: None)
        with mock.patch.object(terminals, 'fetch', return_value=result):
            self.assertIsNone(terminals.remote_coordinator('otherhost/t2b'))

    def test_the_block_without_a_space_is_the_last_block_below_the_machines_also_when_it_waits(self):
        terminals = [self.row('t1', space=None, state='blocked'), self.row('t2', space='beta'),
                     self.row('t3', space='alpha', state='blocked'), self.row('t4', space=None),
                     self.row('otherhost/t9', 'coordinator', machine='otherhost')]
        # The other blocks keep their order: a waiting block first, then the list order, then the machines.
        self.assertEqual([['t3'], ['t2'], ['otherhost/t9'], ['t1', 't4']], self.addresses(('ok', terminals)))
        # The open queue orders panes with the same time by this order.
        self.assertEqual(['t3', 't2', 'otherhost/t9', 't1', 't4'],
                         [t['address'] for t in self.chat_front.inbox_terminals(terminals)])


class ChatPwaTests(unittest.TestCase):
    """Focused checks for the phone PWA front: read-only screen fallback, other-host hiding, host manifest and public origin."""

    BRIDGE = (
        'import json, os, sys\n'
        'from pathlib import Path\n'
        'root = Path(sys.argv[0]).parent\n'
        # No O_CREAT: the test creates each log before Servr starts; a late write adds no entry to a folder in removal.
        'try:\n'
        '    fd = os.open(root / "calls.jsonl", os.O_WRONLY | os.O_APPEND)\n'
        'except FileNotFoundError:\n'
        '    fd = None\n'
        'if fd is not None:\n'
        '    with os.fdopen(fd, "ab") as handle:\n'
        '        handle.write((json.dumps({"argv": sys.argv[1:]}) + "\\n").encode("utf-8"))\n'
        'mode = sys.argv[1]\n'
        'if mode == "list":\n'
        '    print(json.dumps({"v": 1, "terminals": [\n'
        '        {"address": "t1", "name": "local-one", "machine": None, "space": "demo",\n'
        '         "agent": "claude-code", "state": "working", "chat": "record", "can_send": True,\n'
        '         "title": "Local work", "cwd": "/work/demo"},\n'
        '        {"address": "prox/t2", "name": "remote-two", "machine": "otherhost", "space": "demo",\n'
        '         "agent": "claude-code", "state": "blocked", "chat": "record", "can_send": False,\n'
        '         "title": "Remote work", "cwd": "/work/remote"},\n'
        '        {"address": "other/t3", "name": "remote-three", "machine": None, "space": "demo",\n'
        '         "agent": "pi", "state": "idle", "chat": "record", "can_send": False,\n'
        '         "title": "Slash addr", "cwd": "/work/other"},\n'
        '    ]}))\n'
        'elif mode == "screen":\n'
        '    print(json.dumps({"v": 1, "address": sys.argv[2], "text": "$ echo ok\\nok\\n", "cut": False}))\n'
        'else:\n'
        '    sys.exit(2)\n'
    )

    def setUp(self):
        self.scratch = Scratch(self)
        self.port = self.scratch.port
        self.tools = self.scratch.base / 'tools'
        self.tools.mkdir()
        (self.tools / 'calls.jsonl').touch()
        program = self.tools / 'herdr-chat-bridge'
        program.write_text(f'#!{sys.executable}\n' + self.BRIDGE, encoding='utf-8')
        program.chmod(0o755)
        self.scratch.env['PATH'] = f'{self.tools}:' + self.scratch.env['PATH']
        self.public_name = '.'.join(('servr', 'example', 'org'))
        self.host = '.'.join(('servr-pwa', 'tail0', 'ts', 'net'))
        self.login = 'owner-login'
        self.scratch.servr_ok('setup', '--public-origin', 'https://' + self.public_name)
        self.update_config(tailnetServeHost=self.host, tailnetOwnerLogin=self.login)
        self.scratch.servr_ok('start')
        self.session = {'Cookie': cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1])}
        self.owner = {'Tailscale-User-Login': self.login}

    def update_config(self, **updates):
        cfg = self.scratch.home / '.config/tenant-servr/config.json'
        data = json.loads(cfg.read_text(encoding='utf-8'))
        for key, value in updates.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        cfg.write_text(json.dumps(data), encoding='utf-8')

    def calls(self):
        path = self.tools / 'calls.jsonl'
        if not path.exists():
            return []
        return [json.loads(line)['argv'] for line in path.read_text(encoding='utf-8').splitlines() if line]

    def test_logout_page_forbids_storage(self):
        status, headers, _ = request(self.port, '/logout', host=self.public_name, headers=self.session, token=False)
        self.assertEqual(200, status)
        self.assertIn('no-store', {part.strip().lower() for part in headers['cache-control'].split(',')})

        status, headers, _ = request(self.port, '/logout', headers=self.session, token=False)
        self.assertEqual(303, status)
        self.assertIn('"cache"', {part.strip() for part in headers.get('clear-site-data', '').split(',')})

    def test_screen_fallback_sends_no_command_other_than_screen(self):
        self.assertEqual(401, request(self.port, '/chat/screen/t7', token=False)[0])
        self.assertEqual(405, request(self.port, '/chat/screen/t7', method='POST', headers=self.session, token=False)[0])
        self.assertEqual(403, request(self.port, '/chat/screen/prox/t2', headers=self.session, token=False)[0])
        self.assertEqual(403, request(self.port, '/chat/screen/t7', host=self.host, token=False,
                                      unix=self.scratch.socket)[0])
        self.assertEqual([], self.calls())
        self.assertEqual(200, request(self.port, '/chat/screen/t7', headers=self.session, token=False)[0])
        self.assertEqual(200, request(self.port, '/chat/screen/t7', host=self.host, headers=self.owner, token=False,
                                      unix=self.scratch.socket)[0])
        recorded = self.calls()
        self.assertTrue(recorded)
        self.assertTrue(all(argv == ['screen', 't7'] for argv in recorded))

    def test_public_origin_refuses_screen_route_and_starts_no_bridge(self):
        status, _, _ = request(self.port, '/chat/screen/t7', host=self.public_name, headers=self.session, token=False)
        self.assertEqual(404, status)
        self.assertEqual([], self.calls())
        # On publicOrigin, inbox and thread pages keep Claude Code question cards read-only, matching PUBLIC_COMMANDS.
        status, _, inbox_pub = request(self.port, '/chat', host=self.public_name, headers=self.session, token=False)
        self.assertEqual(200, status)
        self.assertIn('data-allow-question-answer="false"', inbox_pub.decode('utf-8'))
        status, _, thread_pub = request(self.port, '/chat/t/t1', host=self.public_name, headers=self.session, token=False)
        self.assertEqual(200, status)
        self.assertIn('data-allow-question-answer="false"', thread_pub.decode('utf-8'))
        status, _, thread_local = request(self.port, '/chat/t/t1', headers=self.session, token=False)
        self.assertEqual(200, status)
        self.assertIn('data-allow-question-answer="true"', thread_local.decode('utf-8'))

    def test_other_host_panes_are_not_in_the_list_and_other_host_link_follows_config(self):
        other_url = 'https://' + '.'.join(('other', 'tail0', 'ts', 'net')) + '/chat'
        status, _, raw = request(self.port, '/chat', headers=self.session, token=False)
        self.assertEqual(200, status)
        page = raw.decode('utf-8')
        self.assertIn('local-one', page)
        self.assertNotIn('remote-two', page)
        self.assertNotIn('remote-three', page)
        parsed = Elements()
        parsed.feed(page)
        parsed.close()
        self.assertEqual([], [href for href in parsed.hrefs if href == other_url])
        # With chatOtherHostUrl set, one link to the configured host appears.
        self.update_config(chatOtherHostUrl=other_url, chatOtherHostName='Herdr 3090')
        status, _, raw = request(self.port, '/chat', headers=self.session, token=False)
        self.assertEqual(200, status)
        parsed = Elements()
        parsed.feed(raw.decode('utf-8'))
        parsed.close()
        self.assertEqual([other_url], [href for href in parsed.hrefs if href == other_url])
        # Invalid other-host URL falls back safely to no external link.
        self.update_config(chatOtherHostUrl='javascript:alert(1)')
        status, _, raw = request(self.port, '/chat', headers=self.session, token=False)
        self.assertEqual(200, status)
        parsed = Elements()
        parsed.feed(raw.decode('utf-8'))
        parsed.close()
        self.assertEqual([], [href for href in parsed.hrefs if href in ('javascript:alert(1)', other_url)])

    def test_manifest_uses_host_config(self):
        self.update_config(chatPwaName='Herdr Fedora', chatPwaThemeColor='#172d54')
        status, headers, raw = request(self.port, '/chat/manifest.webmanifest', host=self.host, headers=self.owner,
                                       token=False, unix=self.scratch.socket)
        self.assertEqual(200, status)
        self.assertIn('application/manifest+json', headers.get('content-type', ''))
        doc = json.loads(raw.decode('utf-8'))
        self.assertEqual('Herdr Fedora', doc['name'])
        self.assertEqual('#172d54', doc['theme_color'])

    def test_start_with_an_invalid_pwa_key_uses_the_defaults(self):
        self.scratch.servr_ok('off')
        self.update_config(chatPwaThemeColor='not-a-color')
        self.scratch.servr_ok('start')
        status, _, raw = request(self.port, '/chat/manifest.webmanifest', host=self.host, headers=self.owner,
                                 token=False, unix=self.scratch.socket)
        self.assertEqual(200, status)
        self.assertEqual(CHAT_PWA_DEFAULTS['theme_color'], json.loads(raw.decode('utf-8'))['theme_color'])


class ChatInboxReadTests(unittest.TestCase):
    """The JSON read of the inbox (GET /api/v1/chat/terminals) for the app page: the same rows, order, groups, slots and
    links as the classic page, and the flags of the address: the public origin gets no screen, no answer, no push and no
    queue; the serve host answers the owner login only."""

    PERMISSION = {'v': 1, 'type': 'request.open', 'id': 'r1', 'kind': 'permission', 'status': 'pending',
                  'method': 'hook', 'tool': 'Bash', 'arg': 'ls', 'arg_truncated': False,
                  'respond': {'decisions': ['accept', 'decline']}}
    TERMINALS = [
        {'address': 't1', 'name': 'coord', 'machine': None, 'space': 'alpha', 'agent': 'claude-code', 'state': 'idle',
         'chat': 'record', 'role': 'coordinator', 'title': 'Lead', 'updated_at': 1767261600000},
        {'address': 't2', 'name': 'task <b>', 'machine': None, 'space': 'beta', 'agent': 'pi', 'state': 'working',
         'chat': 'record', 'coordinator': 't1', 'cwd': '/work/demo/app', 'updated_at': '1767261600000'},
        {'address': 't3', 'name': 'asks', 'machine': None, 'space': 'beta', 'agent': 'claude-code', 'state': 'blocked',
         'kind': 'question', 'chat': 'record'},
        {'address': 't4', 'name': 'perm', 'machine': None, 'space': 'beta', 'agent': 'claude-code', 'state': 'blocked',
         'kind': 'permission', 'chat': 'record', 'requests_state': 'current', 'requests': [PERMISSION]},
        {'address': 't5', 'name': 'shell', 'machine': None, 'space': None, 'agent': 'claude-code', 'state': 'blocked',
         'chat': 'none'},
        {'address': 'fedora/t9', 'name': 'far', 'machine': 'fedora', 'space': 'alpha', 'agent': 'claude-code',
         'state': 'blocked', 'chat': 'record', 'role': 'coordinator'},
    ]
    BRIDGE = (
        'import json, sys\n'
        f'TERMINALS = {json.dumps(TERMINALS)!r}\n'
        'if sys.argv[1] == "list":\n'
        '    print(json.dumps({"v": 1, "terminals": json.loads(TERMINALS)}))\n'
        'else:\n'
        '    sys.exit(2)\n'
    )
    setUp = ChatPwaTests.setUp
    update_config = ChatPwaTests.update_config

    def read(self, host=None, unix=None, headers=None):
        status, answer_headers, raw = request(self.port, '/api/v1/chat/terminals', host=host, unix=unix,
                                              headers=self.session if headers is None else headers, token=False)
        return status, answer_headers, (json.loads(raw) if status == 200 else None)

    def test_the_read_has_the_rows_of_the_page_and_the_flags_of_the_address(self):
        status, headers, data = self.read()
        self.assertEqual((200, 'application/json', 'no-store'),
                         (status, headers.get('content-type'), headers.get('cache-control')))
        self.assertEqual({'railEnabled': False, 'railHost': None, 'allowScreen': True, 'allowQuestionAnswer': True,
                          'allowPush': True, 'queueEnabled': True}, data['flags'])
        self.assertEqual(('ok', None, 'Herdr', None),
                         (data['list']['state'], data['list']['code'], data['host']['name'], data['host']['otherHost']))
        # The group with no space (Other) is last, also with its waiting pane t5. The page draws it below the machines.
        self.assertEqual(['beta', 'alpha', None], [group['space'] for group in data['groups']])
        blocks = data['groups'][:-1] + data['machines'] + data['groups'][-1:]
        rows = [row for group in blocks for row in group['rows']]
        # The order, the waiting rows and the slots of the classic page of the same list.
        status, _, raw = request(self.port, '/chat', headers=self.session, token=False)
        page = raw.decode('utf-8')
        self.assertEqual(re.findall(r'<article class="pane-row[^"]*" data-address="([^"]*)"', page),
                         [row['address'] for row in rows])
        self.assertEqual(re.findall(r'data-q-slot="([^"]*)"', page),
                         [row['address'] for row in rows if row['slot'] and row['slot']['peek']])
        self.assertEqual(['t3', 't4', 't1', 't2', 'fedora/t9', 't5'], [row['address'] for row in rows])
        by = {row['address']: row for row in rows}
        # A time that is no whole number, and a row of an older bridge with no time, give no time.
        self.assertEqual({'t1': 1767261600000}, {address: row['updatedAt'] for address, row in by.items()
                                                 if row['updatedAt'] is not None})
        self.assertEqual((True, 'task <b>', 'Pi · demo/app', '/chat/t/t2'),
                         (by['t2']['linked'], by['t2']['name'], by['t2']['message'], by['t2']['nameHref']))
        self.assertEqual({'peek': False, 'badge': 'Needs permission · Bash',
                          'link': {'href': '/chat/t/t4', 'words': 'Open thread'}}, by['t4']['slot'])
        self.assertEqual(('/chat/s/t5', '/chat/s/t5', 'Waiting in terminal'),
                         (by['t5']['nameHref'], by['t5']['screenHref'], by['t5']['slot']['badge']))
        self.assertTrue(by['fedora/t9']['slot']['peek'])
        self.assertEqual(('fedora', [{'tone': 'waiting', 'label': 'Waiting'}]),
                         (by['fedora/t9']['machine'], by['fedora/t9']['pills']))
        self.assertEqual(r'<span class="state-pill waiting">Waiting</span>', re.search(
            r'data-address="fedora/t9".*?(<span class="state-pill [^>]*>[^<]*</span>)', page).group(1))
        self.assertEqual(True, data['list']['age'] is not None and data['list']['age']['seconds'] >= 0)

    def test_the_public_origin_gets_its_flags_off_and_the_serve_host_the_owner_only(self):
        status, _, data = self.read(host=self.public_name)
        self.assertEqual(200, status)
        self.assertEqual({'railEnabled': False, 'railHost': None, 'allowScreen': False, 'allowQuestionAnswer': False,
                          'allowPush': False, 'queueEnabled': False}, data['flags'])
        rows = {row['address']: row for group in data['groups'] + data['machines'] for row in group['rows']}
        self.assertEqual([], [row for row in rows.values() if row['screenHref']
                              or '/chat/s/' in (row['nameHref'] or '')
                              or (row['slot'] and row['slot']['link'] and '/chat/s/' in row['slot']['link']['href'])])
        self.assertEqual('Needs permission in terminal · Bash', rows['t4']['slot']['badge'])
        self.assertEqual((None, None), (rows['t5']['nameHref'], rows['t5']['slot']))
        status, _, data = self.read(unix=self.scratch.socket, host=self.host, headers=self.owner)
        self.assertEqual((200, True), (status, data['flags']['allowQuestionAnswer']))
        self.assertEqual(403, self.read(unix=self.scratch.socket, host=self.host, headers={})[0])
        self.assertEqual(403, self.read(unix=self.scratch.socket, host=self.host,
                                        headers={'Tailscale-User-Login': 'someone-else'})[0])
        self.assertEqual(401, self.read(headers={})[0])
        self.assertEqual(401, self.read(host=self.public_name, headers={})[0])
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
        self.assertIsNone(chat_front.inbox_data(('ok', []), rail_enabled=False, rail_host='bench')['flags']['railHost'])


class OwnerRailDraftKeyTests(unittest.TestCase):
    """Node check for the unsent-text `walkr_draftKey` contract in packages/servr/server/web/chat-rail-state.js."""

    SCRIPT = """
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const [web] = process.argv.slice(1);
const { createRailStore, MAX_DRAFTS, STREAM_LIMITS } = await import(pathToFileURL(`${web}/chat-rail-state.js`).href);
const CATALOG = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json";
const SID = "owner-tasks:t1";

const makeSurface = (rows, rev = "r1") => {
  const components = [
    { id: "root", component: "Column", children: ["left"] },
    { id: "lbl_use", component: "Text", text: "Use text" },
  ];
  const left = [];
  const rowsModel = {};
  for (const r of rows) {
    left.push(`row_${r.label}`);
    const ext = { walkr_maxLength: 1000 };
    if (r.draftKey !== undefined) ext.walkr_draftKey = r.draftKey;
    if (r.readOnly) ext.walkr_readOnly = true;
    components.push({
      id: `other_${r.label}`,
      component: "TextField",
      label: "Other answer",
      variant: "shortText",
      value: { "@path": r.path ?? `/rows/${r.label}/other` },
      "@metadata": { extensions: ext },
    });
    components.push({
      id: `use_text_${r.label}`,
      component: "Button",
      child: "lbl_use",
      variant: "default",
      action: {
        event: {
          name: "other",
          context: {
            targetCoordinator: "t1",
            targetLabel: r.label,
            targetRevision: rev,
            [`other_${r.label}`]: { "@path": r.path ?? `/rows/${r.label}/other` },
          },
        },
      },
    });
    components.push({ id: `row_${r.label}`, component: "Row", children: [`other_${r.label}`, `use_text_${r.label}`] });
    rowsModel[r.label] = { other: r.value ?? "" };
  }
  components.push({ id: "left", component: "Column", children: left });
  return { components, dataModel: { rows: rowsModel } };
};

const logs = [];
const store = createRailStore({ log: (line) => logs.push(line) });

// 1. Create surface, type draft into row B; in-place redraw AND same-frame replacement with same key keep it.
const s1 = makeSurface([{ label: "A", draftKey: "k-a" }, { label: "B", draftKey: "k-b" }], "r1");
assert.equal(store.applyFrame(JSON.stringify([{ version: "1.0", createSurface: { surfaceId: SID, catalogId: CATALOG, ...s1 } }])).ok, true);
assert.equal(store.writeInput(SID, "other_B", "keep this draft").ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "keep this draft");

const s1Redraw = makeSurface([{ label: "B", draftKey: "k-b" }], "r1");
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", updateComponents: { surfaceId: SID, components: s1Redraw.components } },
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "", value: s1Redraw.dataModel } },
])).ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "keep this draft");

const s2 = makeSurface([{ label: "B", draftKey: "k-b" }], "r2");
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", deleteSurface: { surfaceId: SID } },
  { version: "1.0", createSurface: { surfaceId: SID, catalogId: CATALOG, ...s2 } },
])).ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "keep this draft");

// 2. Split keyed-to-keyed update on the same path /rows/B/other does NOT copy the old text.
assert.equal(store.applyFrame(JSON.stringify([{
  version: "1.0",
  updateComponents: {
    surfaceId: SID,
    components: [{
      id: "other_B",
      component: "TextField",
      label: "Other answer",
      variant: "shortText",
      value: { "@path": "/rows/B/other" },
      "@metadata": { extensions: { walkr_maxLength: 1000, walkr_draftKey: "k-b-new" } },
    }],
  },
}])).ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "");

// 3. Phone send rule: sending a Button press never drops a draft; if the field disappears (or a press is refused)
//    and the same key reappears editable, the typed text comes back.
assert.equal(store.writeInput(SID, "other_B", "typed answer").ok, true);
assert.equal(store.viewSpec(SID).dataModel.rows.B.other, "typed answer");
// Field disappears (e.g. pending view / row moved to answered), then same key comes back editable.
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", updateComponents: { surfaceId: SID, components: [{ id: "root", component: "Column", children: [] }] } },
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "", value: { rows: { B: { other: "" } } } } },
])).ok, true);
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", updateComponents: { surfaceId: SID, components: [{ id: "root", component: "Column", children: ["left"] }] } },
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "", value: { rows: { B: { other: "" } } } } },
])).ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "typed answer");

// 4. Hidden covering write drops the draft even when the hidden component rebounds to a new path in the same frame;
//    invalid frame is dropped without changing state.
const bad = store.applyFrame(JSON.stringify([{ version: "1.0", updateComponents: { surfaceId: SID, components: [{ id: "bad", component: "UnknownWidget" }] } }]));
assert.equal(bad.ok, false);
assert.equal(store.getSurface(SID).data.rows.B.other, "typed answer");
assert.equal(store.applyFrame(JSON.stringify([
  {
    version: "1.0",
    updateComponents: {
      surfaceId: SID,
      components: [
        { id: "root", component: "Column", children: [] },
        {
          id: "other_B",
          component: "TextField",
          label: "Other answer",
          variant: "shortText",
          value: { "@path": "/rows/B/next" },
          "@metadata": { extensions: { walkr_maxLength: 1000, walkr_draftKey: "k-b-new" } },
        },
      ],
    },
  },
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "/rows/B/next", value: "server next" } },
])).ok, true);
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", updateComponents: { surfaceId: SID, components: [{ id: "root", component: "Column", children: ["left"] }] } },
])).ok, true);
assert.equal(store.getSurface(SID).data.rows.B.next, "server next");

// 5. Keyless edit stays out of producerData and never leaks into a keyed field replacing it on the same path.
assert.equal(store.applyFrame(JSON.stringify([{
  version: "1.0",
  updateComponents: {
    surfaceId: SID,
    components: [{
      id: "other_B",
      component: "TextField",
      label: "Other answer",
      variant: "shortText",
      value: { "@path": "/rows/B/other" },
    }],
  },
}])).ok, true);
assert.equal(store.writeInput(SID, "other_B", "keyless edit").ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "keyless edit");
assert.equal(store.applyFrame(JSON.stringify([{
  version: "1.0",
  updateComponents: {
    surfaceId: SID,
    components: [{
      id: "other_B",
      component: "TextField",
      label: "Other answer",
      variant: "shortText",
      value: { "@path": "/rows/B/other" },
      "@metadata": { extensions: { walkr_maxLength: 1000, walkr_draftKey: "k-after-keyless" } },
    }],
  },
}])).ok, true);
assert.equal(store.getSurface(SID).data.rows.B.other, "");

// 6. Walkr A2UI semantics: "/" writes the empty-name member (not root); literal null writes null; absent value deletes.
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "/", value: "empty-key-member" } },
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "/rows/B/flag", value: null } },
])).ok, true);
assert.equal(store.getSurface(SID).data[""], "empty-key-member");
assert.equal(Object.hasOwn(store.getSurface(SID).data.rows.B, "flag"), true);
assert.equal(store.getSurface(SID).data.rows.B.flag, null);
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", updateDataModel: { surfaceId: SID, path: "/rows/B/flag" } },
])).ok, true);
assert.equal(Object.hasOwn(store.getSurface(SID).data.rows.B, "flag"), false);

// 7. Duplicate key blocks overlay; cap holds at MAX_DRAFTS (32) with exact retained drafts, oldest detached evicted first.
const dup = makeSurface([
  { label: "B", draftKey: "k-dup", path: "/rows/B/other" },
  { label: "C", draftKey: "k-dup", path: "/rows/C/other" },
], "r4");
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", deleteSurface: { surfaceId: SID } },
  { version: "1.0", createSurface: { surfaceId: SID, catalogId: CATALOG, ...dup } },
])).ok, true);
assert.equal(store.getSurface(SID).blockedInputs.has("other_B"), true);
assert.equal(store.writeInput(SID, "other_B", "blocked").ok, false);

const manyRows = Array.from({ length: MAX_DRAFTS + 1 }, (_, i) => ({ label: `R${i}`, draftKey: `k-${i}` }));
const many = makeSurface(manyRows, "r5");
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", deleteSurface: { surfaceId: SID } },
  { version: "1.0", createSurface: { surfaceId: SID, catalogId: CATALOG, ...many } },
])).ok, true);
const expectedDrafts = new Map();
for (let i = 0; i < MAX_DRAFTS; i += 1) {
  store.writeInput(SID, `other_R${i}`, `v${i}`);
  expectedDrafts.set(`k-${i}`, `v${i}`);
}
assert.deepStrictEqual(store.draftsOf(SID), expectedDrafts);
// All 32 are reachable and overlaid -> 33rd is refused with reason draft_limit and exact retained drafts stay intact.
const refused = store.writeInput(SID, `other_R${MAX_DRAFTS}`, "overflow");
assert.equal(refused.ok, false);
assert.equal(refused.reason, "draft_limit");
assert.deepStrictEqual(store.draftsOf(SID), expectedDrafts);
// Keep R0 (oldest draft) reachable but read-only, and detach R1 and R2: the 33rd edit evicts the oldest detached
// draft (k-1) while keeping both the oldest reachable read-only draft (k-0) and the newer detached draft (k-2).
assert.equal(store.applyFrame(JSON.stringify([{
  version: "1.0",
  updateComponents: {
    surfaceId: SID,
    components: [
      {
        id: "left",
        component: "Column",
        children: ["row_R0", ...Array.from({ length: MAX_DRAFTS - 2 }, (_, i) => `row_R${i + 3}`)],
      },
      {
        id: "other_R0",
        component: "TextField",
        label: "Other answer",
        variant: "shortText",
        value: { "@path": "/rows/R0/other" },
        "@metadata": { extensions: { walkr_maxLength: 1000, walkr_draftKey: "k-0", walkr_readOnly: true } },
      },
    ],
  },
}])).ok, true);
assert.equal(store.writeInput(SID, `other_R${MAX_DRAFTS}`, "v32").ok, true);
expectedDrafts.delete("k-1");
expectedDrafts.set(`k-${MAX_DRAFTS}`, "v32");
assert.deepStrictEqual(store.draftsOf(SID), expectedDrafts);

// 8. Surface cap flags overflow and reset() clears surfaces, drafts and capped state.
store.reset();
assert.equal(store.list().length, 0);
assert.equal(store.draftsOf(SID).size, 0);
for (let i = 0; i < STREAM_LIMITS.surfaces; i += 1) {
  const res = store.applyFrame(JSON.stringify([{
    version: "1.0",
    createSurface: { surfaceId: `owner-tasks:s${i}`, catalogId: CATALOG, components: [{ id: "root", component: "Column", children: [] }] },
  }]));
  assert.equal(res.ok, true);
}
assert.equal(store.hasCappedSurfaces(), false);
const capped = store.applyFrame(JSON.stringify([{
  version: "1.0",
  createSurface: { surfaceId: "owner-tasks:s-extra", catalogId: CATALOG, components: [{ id: "root", component: "Column", children: [] }] },
}]));
assert.equal(capped.ok, false);
assert.equal(capped.surfaceCapped, true);
assert.equal(store.hasCappedSurfaces(), true);
store.reset();
assert.equal(store.hasCappedSurfaces(), false);

// 9. Refusal of __proto__ through the writeAt path (writeInputByPath).
const protoTarget = makeSurface([{ label: "A", draftKey: "k-a" }], "r6");
assert.equal(store.applyFrame(JSON.stringify([
  { version: "1.0", createSurface: { surfaceId: SID, catalogId: CATALOG, ...protoTarget } },
])).ok, true);
assert.equal(store.writeInputByPath(SID, "/__proto__/polluted", true).ok, false);
assert.equal({}.polluted, undefined);
store.reset();
"""

    # Reuses the surface harness of SCRIPT. hasActiveDraft() holds the inbox reload, so a wrong false loses typed text.
    ACTIVE_DRAFT_SCRIPT = SCRIPT.split("const logs = [];")[0] + """
const store = createRailStore({ log: () => {} });
const frame = (msgs) => assert.equal(store.applyFrame(JSON.stringify(msgs.map((m) => ({ version: "1.0", ...m })))).ok, true);
const s = makeSurface([{ label: "A", draftKey: "k-a" }, { label: "B", value: "producer text" }, { label: "C" }]);
frame([{ createSurface: { surfaceId: SID, catalogId: CATALOG, ...s } }]);

// (b) An untouched field that the producer filled, and a field changed back to the producer value, hold nothing.
assert.equal(store.hasActiveDraft(), false);
assert.equal(store.writeInput(SID, "other_B", "producer text").ok, true);
assert.equal(store.hasActiveDraft(), false);

// (a) Typed text that differs from the producer value holds the reload, keyed or keyless.
assert.equal(store.writeInput(SID, "other_A", "typed").ok, true);
assert.equal(store.hasActiveDraft(), true);
assert.equal(store.writeInput(SID, "other_A", "").ok, true);
assert.equal(store.hasActiveDraft(), false);
assert.equal(store.writeInput(SID, "other_C", "keyless typed").ok, true);
assert.equal(store.hasActiveDraft(), true);
assert.equal(store.writeInput(SID, "other_C", "").ok, true);
assert.equal(store.writeInput(SID, "other_A", "typed").ok, true);
assert.equal(store.hasActiveDraft(), true);

// (c) The producer removes row A: the kept, detached draft holds nothing.
const gone = makeSurface([{ label: "B", value: "producer text" }, { label: "C" }]);
frame([
  { updateComponents: { surfaceId: SID, components: gone.components } },
  { updateDataModel: { surfaceId: SID, path: "", value: gone.dataModel } },
]);
assert.equal(store.draftsOf(SID).get("k-a"), "typed");
assert.equal(store.hasActiveDraft(), false);

// A reset drops every draft.
frame([{ createSurface: { surfaceId: SID, catalogId: CATALOG, ...s } }]);
assert.equal(store.hasActiveDraft(), true);
store.reset();
assert.equal(store.hasActiveDraft(), false);
"""

    RECONNECT_STATUS_SCRIPT = """
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const [web] = process.argv.slice(1);
const { A2UI_BASIC_CATALOG } = await import(pathToFileURL(`${web}/a2ui.js`).href);
const { mountOwnerRail } = await import(pathToFileURL(`${web}/chat-rail.js`).href);

class FakeClassList {
  constructor() { this.items = new Set(); }
  add(...names) { for (const n of names) if (n) this.items.add(n); }
  remove(...names) { for (const n of names) this.items.delete(n); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.items.has(name)) { this.items.delete(name); return false; }
      this.items.add(name); return true;
    }
    if (force) this.items.add(name);
    else this.items.delete(name);
    return Boolean(force);
  }
  contains(name) { return this.items.has(name); }
}

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.dataset = {};
    this.hidden = false;
    this.classList = new FakeClassList();
    this._className = "";
    this.textContent = "";
    this._listeners = new Map();
  }
  set className(value) {
    this._className = String(value || "");
    this.classList = new FakeClassList();
    for (const part of this._className.split(/\\s+/)) this.classList.add(part);
  }
  get className() { return this._className; }
  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") node.parentNode = this;
      this.children.push(node);
    }
  }
  prepend(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") node.parentNode = this;
    }
    this.children.unshift(...nodes);
  }
  replaceChildren(...nodes) {
    for (const child of this.children) {
      if (child && typeof child === "object") child.parentNode = null;
    }
    this.children = [];
    this.append(...nodes);
  }
  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
  }
  setAttribute() {}
  addEventListener(type, fn) {
    const list = this._listeners.get(type) ?? [];
    list.push(fn);
    this._listeners.set(type, list);
  }
  click() {
    for (const fn of this._listeners.get("click") ?? []) fn({ target: this });
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}

const findById = (root, id) => {
  if (!root || typeof root !== "object") return null;
  if (root.dataset?.a2uiId === id) return root;
  for (const child of root.children ?? []) {
    const found = findById(child, id);
    if (found) return found;
  }
  return null;
};

globalThis.document = {
  createElement: (tag) => new FakeElement(tag),
  addEventListener() {},
};
globalThis.location = { protocol: "http:", host: "unused" };
let activeSocket = null;
class FakeWebSocket extends EventTarget {
  constructor() { super(); activeSocket = this; this.readyState = 1; }
  send() {}
  close() { this.readyState = 3; }
}
FakeWebSocket.OPEN = 1;
globalThis.WebSocket = FakeWebSocket;

const timers = new Map();
let nextTimerId = 0;
globalThis.setTimeout = (fn, ms) => {
  const id = ++nextTimerId;
  timers.set(id, { fn, ms });
  return id;
};
globalThis.clearTimeout = (id) => { timers.delete(id); };

const slot = new FakeElement("section");
slot.dataset.railEnabled = "true";
const controller = mountOwnerRail(slot);

const statusBar = slot.children.find((node) => node.classList.contains("owner-rail-status"));
const statusLabel = statusBar.children.find((node) => node.classList.contains("owner-rail-label"));
const statusCount = statusBar.children.find((node) => node.classList.contains("owner-rail-count"));
const host = slot.children.find((node) => node.classList.contains("a2ui-host"));
assert.ok(statusBar && statusLabel && statusCount && host);

const deliver = (payload) => {
  activeSocket.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(payload) }));
};

const expectStatus = (state, countText, labelText) => {
  assert.equal(statusBar.dataset.state, state);
  assert.equal(host.hidden, false);
  assert.equal(findById(host, "open_text_1")?.textContent, "Open one");
  assert.equal(findById(host, "open_text_2")?.textContent, "Open two");
  if (countText === "") {
    assert.equal(statusCount.hidden, true);
  } else {
    assert.equal(statusCount.hidden, false);
    assert.equal(statusCount.textContent, countText);
  }
  if (labelText !== undefined) assert.equal(statusLabel.textContent, labelText);
};

const startReconnecting = () => {
  const beforeIds = new Set(timers.keys());
  deliver({ type: "servr.rail", state: "reconnecting" });
  const added = [...timers.entries()].filter(([id]) => !beforeIds.has(id));
  assert.equal(added.length, 1);
  assert.equal(added[0][1].ms, 2000);
  const [id, entry] = added[0];
  return () => {
    assert.equal(timers.has(id), true);
    timers.delete(id);
    entry.fn();
  };
};

// Load one surface with two open rows and an oversized button action while connected.
deliver({ type: "servr.rail", state: "connected" });
deliver([{
  version: "1.0",
  createSurface: {
    surfaceId: "owner-tasks:t1",
    catalogId: A2UI_BASIC_CATALOG,
    components: [
      { id: "root", component: "Column", children: ["left", "submit"] },
      { id: "left", component: "Column", children: ["open_text_1", "open_text_2"] },
      { id: "open_text_1", component: "Text", text: "Open one" },
      { id: "open_text_2", component: "Text", text: "Open two" },
      { id: "submit_label", component: "Text", text: "Submit" },
      {
        id: "submit",
        component: "Button",
        child: "submit_label",
        action: { event: { name: "submit", context: { answer: { "@path": "/answer" } } } },
      },
    ],
    dataModel: { answer: "a".repeat(16600) },
  },
}]);
expectStatus("ready", "2", "Open owner rows");

// Upstream drops without reset: old rows remain; before delay elapses, status stays ready.
let fireDelay = startReconnecting();
expectStatus("ready", "2", "Open owner rows");

// After the reconnect delay, status enters connecting while keeping old rows and open-row count.
fireDelay();
expectStatus("connecting", "2", "Owner tasks: connecting...");

// Once the upstream reconnects, the connecting state clears and rows/count remain intact.
deliver({ type: "servr.rail", state: "connected" });
expectStatus("ready", "2", "Open owner rows");

// An earlier action warning still yields to the delayed connecting state and open-row count.
const submitBtn = findById(host, "submit");
assert.ok(submitBtn);
submitBtn.click();
expectStatus("warn", "");
assert.ok(statusLabel.textContent.startsWith("Action is too large ("));

fireDelay = startReconnecting();
expectStatus("warn", "");
fireDelay();
expectStatus("connecting", "2", "Owner tasks: connecting...");

deliver({ type: "servr.rail", state: "connected" });
expectStatus("ready", "2", "Open owner rows");
controller.stop();
"""

    def test_draftkey_contract_keeps_isolates_drops_caps_and_resets_unsent_text(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.SCRIPT, str(WEB)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_active_draft_is_typed_text_in_a_reachable_field_that_differs_from_the_producer_value(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.ACTIVE_DRAFT_SCRIPT, str(WEB)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_owner_rail_shows_connecting_state_over_old_rows_and_clears_on_reconnect(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.RECONNECT_STATUS_SCRIPT, str(WEB)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_vendored_walkr_a2ui_copies_match_sources_byte_for_byte(self):
        walkr_src = Path(__file__).resolve().parents[1] / 'packages/walkr/src'
        sources = [walkr_src / 'a2ui.js']
        if not all(src.is_file() for src in sources):
            self.skipTest('packages/walkr/src is absent')
        for src in sources:
            copy = WEB / src.name
            self.assertEqual(src.read_bytes(), copy.read_bytes(), src.name)


class WebPushTests(unittest.TestCase):
    """Web Push RFC 8291 encryption vector, minimal payload contract, and subscribe route refusals."""

    # RFC 8291 Section 5 public P-256 point (65-byte uncompressed, on-curve) for tests that do not spawn Node.
    TEST_UA_PUBLIC_B64U = base64.urlsafe_b64encode(bytes.fromhex(
        '042571b2becdfde360551aaf1ed0f4cd366c11cebe555f89bcb7b186a5333917'
        '3168ece2ebe018597bd30479b86e3c8f8eced577ca59187e9246990db682008b0e'
    )).rstrip(b'=').decode('ascii')

    RFC8291_SCRIPT = """
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const [senderPath] = process.argv.slice(1);
const { encryptPayload } = await import(pathToFileURL(senderPath).href);

// RFC 8291 Section 5 worked example (fixed keys, auth secret, salt and plaintext).
const uaPublic = Buffer.from(
  "042571b2becdfde360551aaf1ed0f4cd366c11cebe555f89bcb7b186a5333917"
  + "3168ece2ebe018597bd30479b86e3c8f8eced577ca59187e9246990db682008b0e",
  "hex",
);
const asPrivate = Buffer.from(
  "c9f58f89813e9f8e872e71f42aa64e1757c9254dcc62b72ddc010bb4043ea11c",
  "hex",
);
const authSecret = Buffer.from("05305932a1c7eabe13b6cec9fda48882", "hex");
const salt = Buffer.from("0c6bfaadad67958803092d454676f397", "hex");
const plaintext = Buffer.from("When I grow up, I want to be a watermelon", "utf8");

const body = encryptPayload({ plaintext, uaPublic, authSecret, asPrivate, salt });
const expectedHex =
  "0c6bfaadad67958803092d454676f397"
  + "00001000"
  + "41"
  + "04fe33f4ab0dea71914db55823f73b54948f41306d920732dbb9a59a53286482"
  + "200e597a7b7bc260ba1c227998580992e93973002f3012a28ae8f06bbb78e5ec0f"
  + "f297de5b429bba7153d3a4ae0caa091fd425f3b4b5414add8ab37a19c1bbb05c"
  + "f5cb5b2a2e0562d558635641ec52812c6c8ff42e95ccb86be7cd";

assert.equal(body.toString("hex"), expectedHex);
"""

    def test_sender_reproduces_rfc8291_section5_example(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        sender = Path(__file__).resolve().parents[1] / 'packages/servr/server/push_sender.mjs'
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.RFC8291_SCRIPT, str(sender)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(0, result.returncode, result.stderr)

    def test_send_push_payload_holds_only_title_and_pane_kind(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import push_front
        tag_t1 = 'pane:' + hashlib.sha256(b't1').hexdigest()[:16]
        payloads = [
            push_front.build_payload('question', 'worker-1', title='Herdr Fedora', pane_key='t1'),
            push_front.build_payload('owner row', 'worker-1', title='Herdr Fedora', pane_key='t1'),
            push_front.build_payload('question', 'worker-1', title='Herdr Fedora', pane_key='t2'),
            push_front.build_payload('question', 'worker-1', title='Herdr Fedora'),
        ]
        self.assertEqual([
            {'title': 'Herdr Fedora', 'body': 'worker-1: question', 'tag': tag_t1},
            {'title': 'Herdr Fedora', 'body': 'worker-1: owner row', 'tag': tag_t1},
            {'title': 'Herdr Fedora', 'body': 'worker-1: question', 'tag': 'pane:' + hashlib.sha256(b't2').hexdigest()[:16]},
            {'title': 'Herdr Fedora', 'body': 'worker-1: question'},
        ], payloads)
        with self.assertRaises(ValueError):
            push_front.build_payload('other', 'worker-1', title='Herdr Fedora')

        with tempfile.TemporaryDirectory() as tmp:
            key = base64.urlsafe_b64encode((42).to_bytes(32, 'big')).rstrip(b'=').decode('ascii')
            sub_pub = self.TEST_UA_PUBLIC_B64U
            auth = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
            captured = []

            def fake_sender(node_path, job, env, timeout_seconds=10):
                captured.append(json.loads(job['payload']))
                return {'ok': True, 'status': 201, 'error': None}

            service = push_front.PushService(
                state_dir=Path(tmp),
                env={'PATH': '', push_front.VAPID_KEY_ENV: key},
                pwa_reader=lambda: {'name': 'Herdr 3090'},
                tailnet_reader=lambda: ('.'.join(('box', 'tail0', 'ts', 'net')), 'owner@example.test'),
            )
            endpoint = 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/sub-1'
            service.subscribe({'endpoint': endpoint, 'keys': {'p256dh': sub_pub, 'auth': auth}})
            with (
                mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
                mock.patch.object(push_front, 'derive_vapid_public_key', return_value=sub_pub),
                mock.patch.object(push_front, '_run_sender', side_effect=fake_sender),
            ):
                out = service.send_push('question', 'coord-1', pane_key='t1')
            self.assertEqual(1, out['sent'])
            self.assertEqual([{'title': 'Herdr 3090', 'body': 'coord-1: question', 'tag': tag_t1}], captured)

    def test_subscribe_routes_refuse_public_origin_missing_session_and_wrong_origin_without_writing(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import push_front

        scratch = Scratch(self)
        port = scratch.port
        vapid_key = base64.urlsafe_b64encode((7).to_bytes(32, 'big')).rstrip(b'=').decode('ascii')
        scratch.env[push_front.VAPID_KEY_ENV] = vapid_key
        public_name = '.'.join(('servr', 'example', 'org'))
        tailnet_host = '.'.join(('box', 'tail0', 'ts', 'net'))
        owner_login = 'owner@example.test'
        scratch.servr_ok('setup', '--public-origin', 'https://' + public_name)
        cfg_path = scratch.home / '.config/tenant-servr/config.json'
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg['tailnetServeHost'] = tailnet_host
        cfg['tailnetOwnerLogin'] = owner_login
        cfg_path.write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8')
        scratch.servr_ok('start')

        session_cookie = ('Cookie', cookie_of(log_in(port, stored_key(scratch, None, 'file'))[1]))
        sub_pub = self.TEST_UA_PUBLIC_B64U
        auth = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        endpoint = 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/a'
        sub_body = json.dumps({'endpoint': endpoint, 'keys': {'p256dh': sub_pub, 'auth': auth}}).encode('utf-8')
        unsub_body = json.dumps({'endpoint': endpoint}).encode('utf-8')
        subs_file = scratch.home / '.local/state/tenant-servr' / push_front.SUBSCRIPTIONS_FILE

        # 1. publicOrigin is refused (404) on key, subscribe and unsubscribe.
        pub_headers = {
            session_cookie[0]: session_cookie[1],
            'Origin': 'https://' + public_name,
            'Content-Type': 'application/json',
        }
        self.assertEqual(404, request(port, push_front.KEY_PATH, host=public_name, headers=pub_headers, token=False)[0])
        self.assertEqual(
            404,
            request(port, push_front.SUBSCRIBE_PATH, host=public_name, method='POST', headers=pub_headers, body=sub_body, token=False)[0],
        )
        self.assertEqual(
            404,
            request(port, push_front.UNSUBSCRIBE_PATH, host=public_name, method='POST', headers=pub_headers, body=unsub_body, token=False)[0],
        )

        # 2. Missing session (and CLI token without browser session) is refused (401).
        local_origin = f'http://127.0.0.1:{port}'
        no_sess = {'Origin': local_origin, 'Content-Type': 'application/json'}
        self.assertEqual(401, request(port, push_front.KEY_PATH, headers=no_sess, token=False)[0])
        self.assertEqual(401, request(port, push_front.SUBSCRIBE_PATH, method='POST', headers=no_sess, body=sub_body, token=False)[0])
        self.assertEqual(401, request(port, push_front.UNSUBSCRIBE_PATH, method='POST', headers=no_sess, body=unsub_body, token=False)[0])
        self.assertEqual(401, request(port, push_front.SUBSCRIBE_PATH, method='POST', headers=no_sess, body=sub_body, token=True)[0])

        # 3. Wrong or missing Origin is refused (403) on both loopback and tailnet serve host.
        wrong_origin = 'https://' + '.'.join(('evil', 'example', 'org'))
        for hdrs in (
            {session_cookie[0]: session_cookie[1], 'Origin': wrong_origin, 'Content-Type': 'application/json'},
            {session_cookie[0]: session_cookie[1], 'Content-Type': 'application/json'},
        ):
            self.assertEqual(403, request(port, push_front.SUBSCRIBE_PATH, method='POST', headers=hdrs, body=sub_body, token=False)[0])
            self.assertEqual(403, request(port, push_front.UNSUBSCRIBE_PATH, method='POST', headers=hdrs, body=unsub_body, token=False)[0])

        tailnet_bad_origin = {
            'Tailscale-User-Login': owner_login,
            'Origin': 'http://' + tailnet_host,
            'Content-Type': 'application/json',
        }
        self.assertEqual(
            403,
            request(port, push_front.SUBSCRIBE_PATH, host=tailnet_host, method='POST', headers=tailnet_bad_origin, body=sub_body, token=False, unix=scratch.socket)[0],
        )
        self.assertEqual(
            403,
            request(port, push_front.UNSUBSCRIBE_PATH, host=tailnet_host, method='POST', headers=tailnet_bad_origin, body=unsub_body, token=False, unix=scratch.socket)[0],
        )

        # None of the refused requests wrote any subscription file.
        self.assertFalse(subs_file.exists())

    def test_subscribe_refuses_non_fcm_endpoint_and_writes_nothing(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import push_front

        scratch = Scratch(self)
        port = scratch.port
        node_dir = str(Path(node).parent)
        if node_dir not in scratch.env['PATH'].split(os.pathsep):
            scratch.env['PATH'] = f'{node_dir}{os.pathsep}' + scratch.env['PATH']
        scratch.env[push_front.VAPID_KEY_ENV] = push_front.generate_vapid_private_key()
        scratch.servr_ok('start')

        session_cookie = ('Cookie', cookie_of(log_in(port, stored_key(scratch, None, 'file'))[1]))
        local_origin = f'http://127.0.0.1:{port}'
        headers = {
            session_cookie[0]: session_cookie[1],
            'Origin': local_origin,
            'Content-Type': 'application/json',
        }
        status, _, body = request(port, push_front.KEY_PATH, headers=headers, token=False)
        self.assertEqual(200, status)
        self.assertTrue(json.loads(body.decode('utf-8'))['enabled'])

        auth = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        fcm_host = '.'.join(('fcm', 'googleapis', 'com'))
        bad_endpoints = (
            'https://' + '.'.join(('127', '0', '0', '1')) + ':9443/sub/a',
            'https://' + '.'.join(('push', 'example', 'org')) + '/sub/a',
            f'https://{fcm_host}:8443/fcm/send/a',
            f'https://user@{fcm_host}/fcm/send/a',
        )
        for bad in bad_endpoints:
            payload = json.dumps({'endpoint': bad, 'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth}}).encode('utf-8')
            code, _, _ = request(port, push_front.SUBSCRIBE_PATH, method='POST', headers=headers, body=payload, token=False)
            self.assertEqual(400, code, bad)

        subs_file = scratch.home / '.local/state/tenant-servr' / push_front.SUBSCRIPTIONS_FILE
        self.assertFalse(subs_file.exists())

    def test_held_answers_only_for_the_same_subscription_and_changes_no_subscription(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import push_front

        scratch = Scratch(self)
        port = scratch.port
        node_dir = str(Path(node).parent)
        if node_dir not in scratch.env['PATH'].split(os.pathsep):
            scratch.env['PATH'] = f'{node_dir}{os.pathsep}' + scratch.env['PATH']
        scratch.env[push_front.VAPID_KEY_ENV] = push_front.generate_vapid_private_key()
        public_name = '.'.join(('servr', 'example', 'org'))
        scratch.servr_ok('setup', '--public-origin', 'https://' + public_name)
        scratch.servr_ok('start')

        cookie = cookie_of(log_in(port, stored_key(scratch, None, 'file'))[1])
        local = {'Cookie': cookie, 'Origin': f'http://127.0.0.1:{port}', 'Content-Type': 'application/json'}
        # The store as the server reads it, through its own reader.
        store = push_front.PushService(state_dir=scratch.state.parent)
        fcm_host = '.'.join(('fcm', 'googleapis', 'com'))

        def subscription(name, auth):
            return {'endpoint': f'https://{fcm_host}/fcm/send/{name}',
                    'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth}}

        def held(obj, host=None, headers=local):
            """The `held` value of a 200 answer, else the status."""
            status, _, body = request(port, '/chat/push/held', host=host, method='POST', headers=headers,
                                      body=json.dumps(obj).encode('utf-8'), token=False)
            return json.loads(body.decode('utf-8'))['held'] if status == 200 else status

        def subscribe(obj):
            status = request(port, push_front.SUBSCRIBE_PATH, method='POST', headers=local,
                             body=json.dumps(obj).encode('utf-8'), token=False)[0]
            self.assertEqual(200, status)

        auth_a, auth_b = (base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
                          for _ in range(2))
        first, second = subscription('a', auth_a), subscription('b', auth_b)
        self.assertIs(False, held(first))
        self.assertEqual([], store.list_subscriptions())  # the read created no subscription

        subscribe(first)
        subscribe(second)
        before = store.list_subscriptions()
        self.assertIs(True, held(first))
        self.assertIs(False, held(subscription('a', auth_b)))  # the same endpoint with another key

        self.assertEqual(404, held(first, host=public_name, headers=dict(local, Origin='https://' + public_name)))
        self.assertEqual(401, held(first, headers={'Origin': local['Origin'], 'Content-Type': 'application/json'}))
        self.assertEqual(403, held(first, headers=dict(local, Origin='https://' + '.'.join(('evil', 'example', 'org')))))

        # The reads changed no subscription and moved none: the older one is still first.
        self.assertEqual([first['endpoint'], second['endpoint']], [item['endpoint'] for item in before])
        self.assertEqual(before, store.list_subscriptions())

    PUSH_CAP_SCRIPT = """
import assert from "node:assert/strict";

const [swSource, rawMaxOpen] = process.argv.slice(1);
const maxOpen = Number(rawMaxOpen);
assert.ok(Number.isInteger(maxOpen) && maxOpen > 0);

const runPush = async (initial, payload, { getNotifications } = {}) => {
  const handlers = {};
  const closed = [];
  const shown = [];
  const open = initial.map((item) => ({
    tag: item.tag,
    timestamp: item.timestamp,
    close: () => { closed.push(item.tag); },
  }));
  const fakeSelf = {
    location: { origin: "http://servr.test" },
    addEventListener: (type, handler) => { handlers[type] = handler; },
    skipWaiting: () => {},
    clients: { claim: async () => {}, matchAll: async () => [], openWindow: async () => {} },
    registration: {
      getNotifications: getNotifications || (async () => open),
      showNotification: async (title, options) => { shown.push({ title, options }); },
    },
  };
  new Function("self", swSource)(fakeSelf);
  let done = null;
  handlers.push({
    data: { json: () => payload },
    waitUntil: (promise) => { done = promise; },
  });
  await done;
  return { closed, shown };
};

const tagFor = (i) => `pane:${String(i).padStart(2, "0")}`;
const oldest = (count) => Array.from({ length: count }, (_, i) => tagFor(i));

const makeOpen = (count) => {
  // Unordered timestamps so closing by timestamp (not array index) is verified.
  const items = [];
  for (let i = 0; i < count; i += 1) {
    items.push({ tag: tagFor(i), timestamp: 1000 + i * 100 });
  }
  return items.reverse();
};

// At MAX_OPEN notifications of other tags, a new push closes the oldest one and shows the new one.
const atCap = await runPush(makeOpen(maxOpen), { title: "Herdr", body: "worker-1: permission", tag: "pane:new" });
assert.deepEqual(atCap.closed, oldest(1));
assert.deepEqual(atCap.shown, [{ title: "Herdr", options: { body: "worker-1: permission", tag: "pane:new", renotify: true } }]);

// Above MAX_OPEN (MAX_OPEN + 2) notifications of other tags, a new push closes the 3 oldest so MAX_OPEN remain with the new one.
const overCap = await runPush(makeOpen(maxOpen + 2), { title: "Herdr", body: "worker-2: question", tag: "pane:new" });
assert.deepEqual(overCap.closed, oldest(3));
assert.equal(overCap.shown.length, 1);

// At MAX_OPEN with the same tag already open, nothing else is closed because the new one replaces it.
const existingTag = tagFor(Math.floor(maxOpen / 2));
const sameTag = await runPush(makeOpen(maxOpen), { title: "Herdr", body: "worker-1: auth", tag: existingTag });
assert.deepEqual(sameTag.closed, []);
assert.deepEqual(sameTag.shown, [{ title: "Herdr", options: { body: "worker-1: auth", tag: existingTag, renotify: true } }]);

// When getNotifications() rejects, cleanup fails without suppressing the new notification.
const failedCleanup = await runPush(
  [],
  { title: "Herdr", body: "worker-3: blocked", tag: "pane:err" },
  { getNotifications: async () => { throw new Error("getNotifications failed"); } },
);
assert.deepEqual(failedCleanup.closed, []);
assert.deepEqual(failedCleanup.shown, [{ title: "Herdr", options: { body: "worker-3: blocked", tag: "pane:err", renotify: true } }]);
"""

    def test_push_worker_closes_oldest_notifications_at_cap_and_keeps_same_tag_replacement(self):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
        sw_source = chat_front.SW_JS.decode('utf-8')
        match = re.search(r'const MAX_OPEN = (\d+);', sw_source)
        self.assertIsNotNone(match, 'MAX_OPEN declaration missing from chat_front.SW_JS')
        max_open = int(match.group(1))
        self.assertGreater(max_open, 0)
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.PUSH_CAP_SCRIPT, sw_source, str(max_open)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(0, result.returncode, result.stderr)


class PushWatcherTests(unittest.TestCase):
    """Focused checks for PushWatcher: zero-sub idle, initial seed/snapshot silence, blocked episodes, new rail rows, and pending restart."""

    TEST_UA_PUBLIC_B64U = WebPushTests.TEST_UA_PUBLIC_B64U
    TAG_T1 = 'pane:' + hashlib.sha256(b't1').hexdigest()[:16]

    FAKE_BRIDGE = (
        'import sys\n'
        'from pathlib import Path\n'
        'root = Path(sys.argv[0]).parent\n'
        'if sys.argv[1:] != ["list"]:\n'
        '    sys.exit(2)\n'
        'print((root / "state.json").read_text(encoding="utf-8"))\n'
    )

    def _import_modules(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import push_front
            import push_watcher
            import rail_front
        return push_front, push_watcher, rail_front

    def _make_surface(self, surface_id, coord_heading, rows, rev='r1'):
        components = [
            {'id': 'root', 'component': 'Column', 'children': ['header', 'left']},
            {'id': 'hdr_coord', 'component': 'Text', 'text': coord_heading, 'variant': 'caption'},
            {'id': 'header', 'component': 'Row', 'children': ['hdr_coord']},
            {'id': 'lbl_use', 'component': 'Text', 'text': 'Use text'},
        ]
        left = []
        rows_model = {}
        for label, draft_key in rows:
            left.append(f'row_{label}')
            components.append({
                'id': f'other_{label}',
                'component': 'TextField',
                'label': 'Other answer',
                'variant': 'shortText',
                'value': {'@path': f'/rows/{label}/other'},
                '@metadata': {'extensions': {'walkr_maxLength': 1000, 'walkr_draftKey': draft_key}},
            })
            components.append({
                'id': f'use_text_{label}',
                'component': 'Button',
                'child': 'lbl_use',
                'variant': 'default',
                'action': {'event': {'name': 'other', 'context': {
                    'targetCoordinator': surface_id.split(':', 1)[1],
                    'targetLabel': label,
                    'targetRevision': rev,
                    f'other_{label}': {'@path': f'/rows/{label}/other'},
                }}},
            })
            components.append({'id': f'row_{label}', 'component': 'Row', 'children': [f'other_{label}', f'use_text_{label}']})
            rows_model[label] = {'other': ''}
        components.append({'id': 'left', 'component': 'Column', 'children': left})
        return components, {'rows': rows_model}

    def _write_bridge_state(self, tools, doc):
        tmp = tools / 'state.json.tmp'
        tmp.write_text(json.dumps(doc), encoding='utf-8')
        os.replace(tmp, tools / 'state.json')

    def _make_bridge(self, base, initial_doc):
        tools = base / 'tools'
        tools.mkdir()
        self._write_bridge_state(tools, initial_doc)
        prog = tools / 'herdr-chat-bridge'
        prog.write_text(f'#!{sys.executable}\n' + self.FAKE_BRIDGE, encoding='utf-8')
        prog.chmod(0o755)
        return tools

    def _wait(self, predicate, timeout=60):
        end = time.monotonic() + timeout
        while not predicate():
            self.assertLess(time.monotonic(), end, 'timed out waiting for watcher condition')
            time.sleep(0.02)

    def _make_harness(self, initial_bridge_doc, initial_rail_messages=None, *,
                      pane_cooldown=0.0, poll_interval=0.05, clock=time.monotonic):
        push_front, push_watcher, rail_front = self._import_modules()
        tmp = tempfile.TemporaryDirectory(prefix='servr-watch-')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        tools = self._make_bridge(base, initial_bridge_doc)
        key = base64.urlsafe_b64encode((19).to_bytes(32, 'big')).rstrip(b'=').decode('ascii')
        auth = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        endpoint = 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/watch-1'
        sub = {'endpoint': endpoint, 'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth}}

        producer = None
        hub = None
        if initial_rail_messages is not None:
            producer = FakeRailProducer(initial_rail_messages)
            self.addCleanup(producer.close)
            hub = rail_front.RailHub('127.0.0.1', producer.port, '/a2ui', lambda _m: None, idle_close_seconds=0.1)

        sent = []
        logs = []
        trace_lock = threading.Lock()
        polls = []
        rail = {'seeded': False, 'frames': 0}

        def fake_sender(_node_path, job, _env, timeout_seconds=10):
            with trace_lock:
                sent.append(json.loads(job['payload']))
            return {'ok': True, 'status': 201, 'error': None}

        service = push_front.PushService(
            state_dir=base / 'state',
            log=logs.append,
            env={'PATH': str(tools), push_front.VAPID_KEY_ENV: key},
            pwa_reader=lambda: {'name': 'Herdr Fedora'},
            tailnet_reader=lambda: ('.'.join(('box', 'tail0', 'ts', 'net')), 'owner@example.test'),
        )
        watcher = push_watcher.PushWatcher(
            service,
            rail_hub=hub,
            log=logs.append,
            poll_interval=poll_interval,
            pane_cooldown=pane_cooldown,
            clock=clock,
        )
        orig_poll = watcher._poll_bridge
        orig_rail = watcher._handle_rail_event

        def tracked_poll(pane_states, pane_names, pane_seeded):
            res = orig_poll(pane_states, pane_names, pane_seeded)
            with trace_lock:
                polls.append((res, dict(pane_states)))
            return res

        def tracked_rail(kind, payload, rail_surfaces, rail_seeded, sync_deadline, sync_timed_out, pane_names):
            res = orig_rail(kind, payload, rail_surfaces, rail_seeded, sync_deadline, sync_timed_out, pane_names)
            with trace_lock:
                rail['seeded'] = res[0]
                if kind == 'frame':
                    rail['frames'] += 1
            return res

        watcher._poll_bridge = tracked_poll
        watcher._handle_rail_event = tracked_rail
        service.set_on_change(watcher.sync)

        def cleanup():
            watcher.stop()
            if hub is not None:
                hub.stop()

        self.addCleanup(cleanup)
        return push_front, push_watcher, tools, service, watcher, hub, producer, sub, sent, logs, polls, rail, fake_sender

    def test_first_poll_and_rail_snapshot_push_nothing_then_new_owner_row_pushes_once(self):
        doc = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'coord-alpha', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'can_send': True},
            {'address': 'prox/t2', 'name': 'remote-pane', 'machine': 'otherhost', 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'can_send': False},
        ]}
        comps_init, model_init = self._make_surface('owner-tasks:t1', 'coord-alpha \u00b7 t1', [('A', 'k-a')])
        initial_rail = [{
            'version': '1.0',
            'createSurface': {
                'surfaceId': 'owner-tasks:t1',
                'catalogId': 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
                'components': comps_init,
                'dataModel': model_init,
            },
        }]
        now = [0.0]
        push_front, _pw, tools, service, watcher, _hub, producer, sub, sent, _logs, polls, rail, fake_sender = (
            self._make_harness(
                doc,
                initial_rail_messages=initial_rail,
                poll_interval=10.0,
                clock=lambda: now[0],
            )
        )
        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
            mock.patch.object(push_front, '_run_sender', side_effect=fake_sender),
        ):
            service.subscribe(sub)
            self._wait(lambda: len(polls) >= 1 and polls[-1][0] and rail['seeded'] and watcher.sender_idle())
            self.assertEqual([], sent)

            comps_next, model_next = self._make_surface(
                'owner-tasks:t1', 'coord-alpha \u00b7 t1', [('A', 'k-a'), ('B', 'k-b')], rev='r2',
            )
            update_frame = [
                {'version': '1.0', 'updateComponents': {'surfaceId': 'owner-tasks:t1', 'components': comps_next}},
                {'version': '1.0', 'updateDataModel': {'surfaceId': 'owner-tasks:t1', 'path': '', 'value': model_next}},
            ]
            frames_before = rail['frames']
            producer.broadcast(update_frame)
            self._wait(lambda: rail['frames'] > frames_before and len(sent) == 1 and watcher.sender_idle())

            # Redraw repeating k-a and k-b must not push again.
            frames_after_new = rail['frames']
            producer.broadcast(update_frame)
            self._wait(lambda: rail['frames'] > frames_after_new and watcher.sender_idle())
            self.assertEqual([{'title': 'Herdr Fedora', 'body': 'coord-alpha: owner row', 'tag': self.TAG_T1}], sent)
            self.assertEqual([], producer.received)

    def test_blocked_episode_pushes_once_per_episode_and_new_episode_pushes_again(self):
        doc_working = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'working', 'chat': 'record', 'can_send': True},
            {'address': 'prox/t9', 'name': 'remote-9', 'machine': 'otherhost', 'space': 'demo',
             'agent': 'claude-code', 'state': 'working', 'chat': 'record', 'can_send': False},
        ]}
        doc_blocked_q = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'can_send': True},
            {'address': 'prox/t9', 'name': 'remote-9', 'machine': 'otherhost', 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'can_send': False},
        ]}
        doc_blocked_wait = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'chat': 'record', 'can_send': True},
        ]}
        push_front, _pw, tools, service, watcher, _hub, _producer, sub, sent, _logs, polls, _rail, fake_sender = (
            self._make_harness(doc_working, initial_rail_messages=None, pane_cooldown=0.0)
        )
        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
            mock.patch.object(push_front, '_run_sender', side_effect=fake_sender),
        ):
            service.subscribe(sub)
            self._wait(lambda: len(polls) >= 1 and polls[-1][0] and watcher.sender_idle())
            self.assertEqual([], sent)

            # Transition to blocked: one push even after a follow-up poll while staying blocked; remote pane ignored.
            self._write_bridge_state(tools, doc_blocked_q)
            self._wait(lambda: len(sent) == 1 and watcher.sender_idle())
            after_blocked = len(polls)
            self._wait(lambda: len(polls) > after_blocked and polls[-1][1].get('t1') == 'blocked' and watcher.sender_idle())
            self.assertEqual([{'title': 'Herdr Fedora', 'body': 'worker-1: question', 'tag': self.TAG_T1}], sent)

            # Leave blocked, confirm the watcher consumed `working`, then enter a new blocked episode without `kind`.
            self._write_bridge_state(tools, doc_working)
            self._wait(lambda: polls[-1][1].get('t1') == 'working' and watcher.sender_idle())
            self._write_bridge_state(tools, doc_blocked_wait)
            self._wait(lambda: len(sent) == 2 and watcher.sender_idle())
            self.assertEqual([
                {'title': 'Herdr Fedora', 'body': 'worker-1: question', 'tag': self.TAG_T1},
                {'title': 'Herdr Fedora', 'body': 'worker-1: waiting', 'tag': self.TAG_T1},
            ], sent)

    def test_resubscribe_while_old_delivery_stops_restarts_watcher(self):
        doc_working = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'working', 'chat': 'record', 'can_send': True},
        ]}
        doc_blocked_q = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'can_send': True},
        ]}
        doc_blocked_wait = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'chat': 'record', 'can_send': True},
        ]}
        push_front, push_watcher, tools, service, watcher, _hub, _producer, sub1, _sent, _logs, polls, _rail, _ = (
            self._make_harness(doc_working, initial_rail_messages=None, pane_cooldown=0.0)
        )
        auth2 = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        sub2 = {
            'endpoint': 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/watch-2',
            'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth2},
        }
        first_send_started = threading.Event()
        release_first_send = threading.Event()
        gate_timed_out = threading.Event()
        delivered_lock = threading.Lock()
        delivered = []

        def gated_sender(_node_path, job, _env, timeout_seconds=10, cancel=None):
            if not first_send_started.is_set():
                first_send_started.set()
                if not release_first_send.wait(timeout=30.0):
                    gate_timed_out.set()
                    return {'ok': False, 'status': None, 'error': 'gate_timeout'}
            with delivered_lock:
                delivered.append((job['endpoint'], json.loads(job['payload'])))
            return {'ok': True, 'status': 201, 'error': None}

        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
            mock.patch.object(push_front, '_run_sender', side_effect=gated_sender),
            mock.patch.object(push_watcher, 'JOIN_TIMEOUT_SECONDS', 0.05),
        ):
            try:
                service.subscribe(sub1)
                self._wait(lambda: len(polls) >= 1 and polls[-1][0])

                self._write_bridge_state(tools, doc_blocked_q)
                self.assertTrue(first_send_started.wait(timeout=60))

                # Unsubscribe then subscribe while the old delivery is still blocked in flight.
                service.unsubscribe(sub1['endpoint'])
                service.subscribe(sub2)
                polls_before_release = len(polls)
            finally:
                release_first_send.set()

            # Once the old delivery exits, the pending start launches a replacement watcher for sub2.
            self._wait(lambda: watcher.running() and len(polls) > polls_before_release and polls[-1][0])
            self._write_bridge_state(tools, doc_working)
            self._wait(lambda: polls[-1][1].get('t1') == 'working' and watcher.sender_idle())
            self._write_bridge_state(tools, doc_blocked_wait)
            self._wait(lambda: len(delivered) == 2 and watcher.sender_idle())
            self.assertEqual((sub2['endpoint'], {'title': 'Herdr Fedora', 'body': 'worker-1: waiting', 'tag': self.TAG_T1}), delivered[1])
            self.assertFalse(gate_timed_out.is_set(), 'sender gate timed out before test released it')

    def test_stop_cancels_active_sender_and_skips_remaining_endpoints(self):
        doc = {'v': 1, 'terminals': []}
        now = [0.0]
        push_front, _pw, tools, service, watcher, _hub, _producer, sub1, _sent, _logs, _polls, _rail, _ = (
            self._make_harness(doc, initial_rail_messages=None, poll_interval=10.0, clock=lambda: now[0])
        )
        auth2 = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        sub2 = {
            'endpoint': 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/watch-2',
            'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth2},
        }
        pid_file = tools / 'sender.pid'
        calls_file = tools / 'sender.calls'
        fake_node = tools / 'fake-node'
        fake_node.write_text(
            f'#!{sys.executable}\n'
            'import os, sys, time\n'
            'from pathlib import Path\n'
            'root = Path(sys.argv[0]).parent\n'
            'with (root / "sender.calls").open("a", encoding="utf-8") as fh:\n'
            '    fh.write("call\\n")\n'
            '(root / "sender.pid").write_text(str(os.getpid()), encoding="utf-8")\n'
            'sys.stdin.read()\n'
            'time.sleep(60)\n',
            encoding='utf-8',
        )
        fake_node.chmod(0o755)
        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value=str(fake_node)),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
        ):
            service.subscribe(sub1)
            service.subscribe(sub2)
            watcher._enqueue_pushes([('question', 'worker-1', 't1')])
            self._wait(lambda: pid_file.exists() and pid_file.read_text(encoding='utf-8').strip().isdigit())
            sender_pid = int(pid_file.read_text(encoding='utf-8').strip())
            stop_started = time.monotonic()
            watcher.stop()
            stop_elapsed = time.monotonic() - stop_started
            self.assertLess(stop_elapsed, 2.5)
            self.assertEqual(['call'], calls_file.read_text(encoding='utf-8').splitlines())
            try:
                os.kill(sender_pid, 0)
                alive = True
            except ProcessLookupError:
                alive = False
            self.assertFalse(alive)

    def test_rate_limit_applies_at_delivery_start_once_per_event(self):
        doc = {'v': 1, 'terminals': []}
        now = [0.0]
        push_front, push_watcher, tools, service, watcher, _hub, _producer, sub1, _sent, _logs, _polls, _rail, _ = (
            self._make_harness(doc, initial_rail_messages=None, pane_cooldown=60.0, poll_interval=10.0, clock=lambda: now[0])
        )
        auth2 = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        sub2 = {
            'endpoint': 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/watch-2',
            'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth2},
        }
        gate_started = threading.Event()
        release_gate = threading.Event()
        gate_timed_out = threading.Event()
        seen_lock = threading.Lock()
        seen = []

        def fake_sender(_node_path, job, _env, timeout_seconds=10, cancel=None):
            payload = json.loads(job['payload'])
            with seen_lock:
                seen.append((now[0], job['endpoint'], payload['body']))
            if payload['body'] == 'gate: waiting' and not gate_started.is_set():
                gate_started.set()
                if not release_gate.wait(timeout=30.0):
                    gate_timed_out.set()
                    return {'ok': False, 'status': None, 'error': 'gate_timeout'}
            return {'ok': True, 'status': 201, 'error': None}

        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
            mock.patch.object(push_front, '_run_sender', side_effect=fake_sender),
        ):
            try:
                service.subscribe(sub1)
                service.subscribe(sub2)
                watcher._enqueue_pushes([('waiting', 'gate', 't1'), ('waiting', 'same pane', 't2')])
                self.assertTrue(gate_started.wait(timeout=60))
                now[0] = 61.0
                watcher._enqueue_pushes([('waiting', 'same pane', 't2')])
            finally:
                release_gate.set()
            self._wait(lambda: watcher.sender_idle() and len(seen) >= 4)
            self.assertFalse(gate_timed_out.is_set(), 'sender gate timed out before test released it')
            # First `same pane` event fans out to both phones at t=61; pending duplicate coalesces.
            self.assertEqual([
                (0.0, sub1['endpoint'], 'gate: waiting'),
                (61.0, sub2['endpoint'], 'gate: waiting'),
                (61.0, sub1['endpoint'], 'same pane: waiting'),
                (61.0, sub2['endpoint'], 'same pane: waiting'),
            ], seen)

            # Still within 60s of delivery start (61 -> 90), a new event for the same pane is dropped.
            now[0] = 90.0
            watcher._enqueue_pushes([('waiting', 'same pane', 't2')])
            self._wait(lambda: watcher.sender_idle())
            self.assertEqual(4, len(seen))

            # Once 60s elapse from delivery start (61 -> 121), a same-pane burst coalesces and does not crowd out `t3`.
            now[0] = 121.0
            watcher._enqueue_pushes(
                [('waiting', 'same pane', 't2')] * push_watcher.MAX_SEND_QUEUE + [('owner row', 'other pane', 't3')]
            )
            self._wait(lambda: watcher.sender_idle() and len(seen) == 8)
            self.assertEqual([
                (121.0, sub1['endpoint'], 'same pane: waiting'),
                (121.0, sub2['endpoint'], 'same pane: waiting'),
                (121.0, sub1['endpoint'], 'other pane: owner row'),
                (121.0, sub2['endpoint'], 'other pane: owner row'),
            ], seen[4:])

    def test_send_logs_one_result_line_and_never_endpoint(self):
        doc_working = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'working', 'chat': 'record', 'can_send': True},
        ]}
        doc_blocked = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo',
             'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'can_send': True},
        ]}
        push_front, _pw, tools, service, watcher, _hub, _producer, _sub, _sent, logs, polls, _rail, _ = (
            self._make_harness(doc_working, initial_rail_messages=None, pane_cooldown=0.0)
        )
        marker = 'cap-endpoint-marker-9c4e'
        fcm_host = '.'.join(('fcm', 'googleapis', 'com'))
        auth1 = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        auth2 = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        sub1 = {'endpoint': f'https://{fcm_host}/fcm/send/{marker}-ok', 'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth1}}
        sub2 = {'endpoint': f'https://{fcm_host}/fcm/send/{marker}-err', 'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth2}}
        calls = []

        def fake_sender(_node_path, job, _env, timeout_seconds=10):
            calls.append(job['endpoint'])
            if job['endpoint'] == sub1['endpoint']:
                return {'ok': True, 'status': 201, 'error': None}
            return {'ok': False, 'status': 403, 'error': 'http_403'}

        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
            mock.patch.object(push_front, '_run_sender', side_effect=fake_sender),
        ):
            service.subscribe(sub1)
            service.subscribe(sub2)
            self._wait(lambda: len(polls) >= 1 and polls[-1][0] and watcher.sender_idle())
            self._write_bridge_state(tools, doc_blocked)
            self._wait(lambda: len(calls) == 2 and watcher.sender_idle())

        result_lines = [line for line in logs if 'sent 1, failed 1, dropped 0' in line]
        self.assertEqual(1, len(result_lines), logs)
        for line in logs:
            self.assertNotIn(marker, line)


class RemoteCoordinatorTests(unittest.TestCase):
    """Contract tests for remote coordinators using the shared fixture."""

    FIXTURE_DIR = Path(__file__).with_name('fixtures') / 'remote-coordinator'
    TEST_UA_PUBLIC_B64U = WebPushTests.TEST_UA_PUBLIC_B64U

    BRIDGE = (
        'import json, os, sys\n'
        'from pathlib import Path\n'
        'root = Path(sys.argv[0]).parent\n'
        # No O_CREAT: the test creates each log before Servr starts; a late write adds no entry to a folder in removal.
        'def append(name, data):\n'
        '    try:\n'
        '        fd = os.open(root / name, os.O_WRONLY | os.O_APPEND)\n'
        '    except FileNotFoundError:\n'
        '        return\n'
        '    with os.fdopen(fd, "ab") as fh:\n'
        '        fh.write(data)\n'
        'mode = sys.argv[1]\n'
        'if mode == "list":\n'
        '    sys.stdout.write((root / "list.json").read_text(encoding="utf-8"))\n'
        '    sys.stdout.flush()\n'
        'elif mode == "stream":\n'
        '    append("starts", f"{os.getpid()}\\n".encode("utf-8"))\n'
        '    sys.stdout.write((root / "stream.jsonl").read_text(encoding="utf-8"))\n'
        '    sys.stdout.flush()\n'
        '    for raw in sys.stdin.buffer:\n'
        '        append("lines", raw)\n'
        'else:\n'
        '    sys.exit(2)\n'
    )

    def test_listed_remote_coordinator_forwards_commands_and_others_get_404(self):
        list_doc = json.loads((self.FIXTURE_DIR / 'list.json').read_text(encoding='utf-8'))
        remote_coord = next(t for t in list_doc['terminals'] if t.get('machine') == 'otherhost')
        list_doc['terminals'].append({
            **remote_coord,
            'address': 'otherhost/t9w',
            'name': 'remote-worker-1',
            'role': 'worker',
        })
        # The fixture hello says that this remote coordinator can send (contract H1c item 1).
        stream_bytes = (self.FIXTURE_DIR / 'stream.jsonl').read_bytes()
        scratch = Scratch(self)
        port = scratch.port
        tools = scratch.base / 'tools'
        tools.mkdir()
        for name in ('starts', 'lines'):
            (tools / name).touch()
        (tools / 'list.json').write_text(json.dumps(list_doc), encoding='utf-8')
        (tools / 'stream.jsonl').write_bytes(stream_bytes)
        prog = tools / 'herdr-chat-bridge'
        prog.write_text(f'#!{sys.executable}\n' + self.BRIDGE, encoding='utf-8')
        prog.chmod(0o755)
        scratch.env['PATH'] = f'{tools}:' + scratch.env['PATH']
        scratch.servr_ok('start')

        cookie = cookie_of(log_in(port, stored_key(scratch, None, 'file'))[1])
        session = ('Cookie', cookie)
        origin = ('Origin', f'http://127.0.0.1:{port}')

        # Inbox links the remote coordinator and omits the listed remote worker.
        status, _, inbox_raw = request(port, '/chat', headers={'Cookie': cookie}, token=False)
        self.assertEqual(200, status)
        links = []

        class InboxInspector(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attr_map = dict(attrs)
                if tag == 'a' and 'href' in attr_map:
                    links.append(attr_map['href'])

        InboxInspector().feed(inbox_raw.decode('utf-8'))
        self.assertIn('/chat/t/otherhost/t2a', links)
        self.assertNotIn('/chat/t/otherhost/t9w', links)
        self.assertNotIn('/chat/s/otherhost/t9w', links)

        # Unlisted, malformed, and non-coordinator remote addresses get 404 on page and socket without starting a bridge.
        for bad_address in ('otherhost/t999', 'BAD/t1', 'otherhost/t9w'):
            with self.subTest(bad_address=bad_address):
                self.assertEqual(404, request(port, f'/chat/t/{bad_address}', headers={'Cookie': cookie}, token=False)[0])
                bad_ws = Client(port, bad_address, (session, origin))
                self.addCleanup(bad_ws.close)
                self.assertEqual(404, bad_ws.status)
        self.assertEqual('', (tools / 'starts').read_text(encoding='utf-8'))

        # Thread page of the listed remote coordinator opens.
        status, _, _ = request(port, '/chat/t/otherhost/t2a', headers={'Cookie': cookie}, token=False)
        self.assertEqual(200, status)

        # WebSocket streams through session.ready and passes a command frame to the bridge stdin.
        ws = Client(port, 'otherhost/t2a', (session, origin))
        self.addCleanup(ws.close)
        self.assertEqual(101, ws.status)
        initial = []
        deadline = time.monotonic() + 5.0
        try:
            while True:
                remaining = deadline - time.monotonic()
                self.assertGreater(remaining, 0, f'timed out waiting for session.ready; got {initial}')
                ws.sock.settimeout(remaining)
                raw = ws.frame()
                self.assertIsNotNone(raw, f'socket closed before session.ready; got {initial}')
                opcode, payload = raw
                if opcode == CLOSE:
                    self.fail(f'socket closed before session.ready; got {initial}')
                if opcode == TEXT:
                    frame = json.loads(payload)
                    initial.append(frame)
                    if frame.get('type') == 'session.ready':
                        break
        except TimeoutError:
            self.fail(f'timed out waiting for session.ready; got {initial}')
        finally:
            ws.sock.settimeout(10)
        by_type = {frame.get('type'): frame for frame in initial}
        self.assertIn('hello', by_type)
        self.assertIs(True, by_type['hello'].get('can_send'))
        frame = b'{"type":"prompt.send","id":"p1","text":"hi"}'
        ws.send(frame)
        lines = tools / 'lines'
        end = time.monotonic() + 5.0
        while not (lines.exists() and lines.read_bytes().endswith(b'\n')):
            self.assertLess(time.monotonic(), end, 'the command frame did not reach the bridge stdin')
            time.sleep(0.05)
        self.assertEqual([json.loads(frame)], [json.loads(raw) for raw in lines.read_bytes().splitlines()])
        ws.close()

    def test_push_for_remote_coordinator_carries_host(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import push_front
            import push_watcher

        fixture = json.loads((self.FIXTURE_DIR / 'list.json').read_text(encoding='utf-8'))
        remote_coord = next(t for t in fixture['terminals'] if t.get('machine') == 'otherhost')
        remote_worker = {
            **remote_coord,
            'address': 'otherhost/t9w',
            'name': 'remote-worker-1',
            'role': 'worker',
        }
        doc_working = {'v': 1, 'terminals': [
            {**remote_coord, 'state': 'working', 'kind': None},
            {**remote_worker, 'state': 'working', 'kind': None},
        ]}
        doc_blocked = {'v': 1, 'terminals': [
            remote_coord,
            {**remote_worker, 'state': 'blocked', 'kind': 'question'},
        ]}

        tmp = tempfile.TemporaryDirectory(prefix='servr-remote-push-')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        tools = base / 'tools'
        tools.mkdir()
        (tools / 'state.json').write_text(json.dumps(doc_working), encoding='utf-8')
        prog = tools / 'herdr-chat-bridge'
        prog.write_text(f'#!{sys.executable}\n' + PushWatcherTests.FAKE_BRIDGE, encoding='utf-8')
        prog.chmod(0o755)

        key = base64.urlsafe_b64encode((23).to_bytes(32, 'big')).rstrip(b'=').decode('ascii')
        auth = base64.urlsafe_b64encode(secrets.token_bytes(16)).rstrip(b'=').decode('ascii')
        endpoint = 'https://' + '.'.join(('fcm', 'googleapis', 'com')) + '/fcm/send/remote-1'
        sub = {'endpoint': endpoint, 'keys': {'p256dh': self.TEST_UA_PUBLIC_B64U, 'auth': auth}}

        sent = []
        logs = []
        polls = []
        lock = threading.Lock()

        def fake_sender(_node_path, job, _env, timeout_seconds=10):
            with lock:
                sent.append(json.loads(job['payload']))
            return {'ok': True, 'status': 201, 'error': None}

        service = push_front.PushService(
            state_dir=base / 'state',
            log=logs.append,
            env={'PATH': str(tools), push_front.VAPID_KEY_ENV: key},
            pwa_reader=lambda: {'name': 'Herdr Fedora'},
            tailnet_reader=lambda: ('.'.join(('box', 'tail0', 'ts', 'net')), 'owner@example.test'),
        )
        watcher = push_watcher.PushWatcher(service, rail_hub=None, log=logs.append, poll_interval=0.05, pane_cooldown=0.0)
        orig_poll = watcher._poll_bridge

        def tracked_poll(pane_states, pane_names, pane_seeded):
            res = orig_poll(pane_states, pane_names, pane_seeded)
            with lock:
                polls.append((res, dict(pane_states)))
            return res

        watcher._poll_bridge = tracked_poll
        service.set_on_change(watcher.sync)
        self.addCleanup(watcher.stop)

        def wait_for(predicate):
            end = time.monotonic() + 5.0
            while not predicate():
                self.assertLess(time.monotonic(), end, 'timed out waiting for remote push')
                time.sleep(0.02)

        with (
            mock.patch.dict(os.environ, {'PATH': f'{tools}:' + os.environ.get('PATH', '')}),
            mock.patch.object(push_front, 'node_program', return_value='/stub/node'),
            mock.patch.object(push_front, 'derive_vapid_public_key', return_value=self.TEST_UA_PUBLIC_B64U),
            mock.patch.object(push_front, '_run_sender', side_effect=fake_sender),
        ):
            service.subscribe(sub)
            wait_for(lambda: len(polls) >= 1 and polls[-1][0] and watcher.sender_idle())
            self.assertEqual([], sent)
            (tools / 'state.json.tmp').write_text(json.dumps(doc_blocked), encoding='utf-8')
            os.replace(tools / 'state.json.tmp', tools / 'state.json')
            wait_for(lambda: len(sent) == 1 and watcher.sender_idle())
            after = len(polls)
            wait_for(lambda: len(polls) > after and watcher.sender_idle())

        expected_tag = 'pane:' + hashlib.sha256(b'otherhost/t2a').hexdigest()[:16]
        self.assertEqual(
            [{'title': 'Herdr Fedora', 'body': 'otherhost / remote-demo-coordinator-1: question', 'tag': expected_tag}],
            sent,
        )
        self.assertTrue(any('otherhost/t2a' in line for line in logs), logs)


class RequestCardTests(unittest.TestCase):
    """Request card controls and the commands they send."""

    FIXTURE_DIR = Path(__file__).with_name('fixtures') / 'chat-requests'
    CARD_CHECK = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [web, dir, mode] = process.argv.slice(1);
let htmlWrites = 0, listeners = 0;
class NodeStub extends EventTarget {
  value = "";
  classList = { toggle() {}, add() {}, remove() {} };
  get childElementCount() { return this.children.length; }
  get isConnected() { return this.root || this.parentNode?.isConnected || false; }
  constructor(tag) { super(); this.tag = tag.toLowerCase(); this.children = []; this.attrs = {}; this.dataset = {}; this._text = ""; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get innerHTML() { return ""; }
  set innerHTML(_v) { htmlWrites += 1; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(type, fn) { listeners += 1; super.addEventListener(type, fn); }
  click() { this.dispatchEvent(new Event("click")); }
  hasAttribute(k) { return k in this.attrs; }
  removeAttribute(k) { delete this.attrs[k]; }
  querySelectorAll() { return []; }
  querySelector(selector) { return selector === '[role="status"]' ? statusRow(this) : null; }
  append(...items) {
    for (const item of items) {
      if (item.tag === "fragment") { this.append(...item.children); continue; }
      if (typeof item !== "string") item.parentNode = this;
      this.children.push(item);
    }
  }
  replaceChildren(...items) {
    for (const child of this.children) if (typeof child !== "string") child.parentNode = null;
    this.children = []; this._text = ""; this.append(...items);
  }
  place(at, items) { for (const item of items) item.parentNode = this; this.children.splice(at, 0, ...items); }
  before(...items) { this.parentNode.place(this.parentNode.children.indexOf(this), items); }
  after(...items) { this.parentNode.place(this.parentNode.children.indexOf(this) + 1, items); }
  prepend(...items) { this.place(0, items); }
  remove() { this.parentNode?.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; }
  replaceWith(next) { this.parentNode.replaceChildren(...this.parentNode.children.map((c) => c === this ? next : c)); }
}
globalThis.document = { createElement: (t) => new NodeStub(t), createElementNS: (_n, t) => new NodeStub(t) };
const walk = (n, out = { tags: [], texts: [], nodes: [] }) => {
  if (typeof n === "string") { out.texts.push(n); return out; }
  out.tags.push(n.tag); out.nodes.push(n); if (n._text) out.texts.push(n._text);
  for (const c of n.children) walk(c, out);
  return out;
};
// What the owner sees: the text of the nodes that are not hidden.
const shownText = (n) => (typeof n === "string" ? n
  : n.hidden === true ? "" : n._text + n.children.map(shownText).join(""));
const buttons = (card) => walk(card).nodes.filter((n) => n.tag === "button");
const sendButton = (card) => only(buttons(card).filter((b) => (b.attrs.role ?? "button") === "button" && shownText(b) === "Send answer"));
const typeAnswer = (field, value) => { field.value = value; field.dispatchEvent(new Event("input")); };
const script = (name) => readFileSync(`${web}/${name}`, "utf8").replaceAll('"/static/', '"' + pathToFileURL(web + "/").href);
const asModule = (source) => "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const tapEach = (card) => { for (const b of buttons(card)) b.click(); };
// The one button that the owner reads as `name`, and the one status row of a card.
const only = (found) => { assert.equal(found.length, 1); return found[0]; };
const button = (card, name) => only(buttons(card).filter((b) => shownText(b) === name));
const statusRow = (card) => only(walk(card).nodes.filter((n) => n.attrs.role === "status"));
const answer = (call) => ({ request_id: call.request_id, session: call.session, decision: call.decision });
const load = (name) => JSON.parse(readFileSync(`${dir}/${name}`, "utf8"));
const hookLine = () => readFileSync(`${dir}/hook-stream-lines.jsonl`, "utf8").trim().split("\n")
  .map((l) => JSON.parse(l)).find((l) => l.type === "request.open" && l.method === "hook");
const { createRequestCard, createRequestController, parseCredsyncWrapper } = await import(pathToFileURL(`${web}/chat-cards.js`).href);

if (mode === "markup") {
  const tool = "<script>window.pwn=1</script>";
  const arg = "<img src=x onerror=alert(1)><mark>cmd</mark>";
  const card = createRequestCard({ ...load("request-open-permission.json"), tool, arg });
  assert.ok(card);
  const { tags, texts } = walk(card);
  assert.equal(htmlWrites, 0);
  for (const bad of ["script", "img", "mark"]) assert.ok(!tags.includes(bad));
  assert.ok(texts.includes(tool) && texts.includes(arg));
} else if (mode === "no-controls") {
  const perm = load("request-open-permission.json"), auth = load("request-open-auth.json");
  for (const line of [perm, auth]) {
    const card = createRequestCard(line);
    assert.ok(card);
    const { tags } = walk(card);
    for (const ctrl of ["button", "input", "select", "textarea", "form", "a"]) assert.ok(!tags.includes(ctrl));
  }
  assert.equal(listeners, 0);
} else if (mode === "thread-draft" || mode === "thread-result" || mode === "thread-gap") {
  const roots = new Map();
  const byId = (id) => {
    if (!roots.has(id)) roots.set(id, Object.assign(new NodeStub("div"), { root: true }));
    return roots.get(id);
  };
  byId("chat").dataset.address = "t3";
  Object.assign(document, {
    documentElement: { toggleAttribute() {} }, getElementById: byId, addEventListener() {},
    createDocumentFragment: () => new NodeStub("fragment"),
  });
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.requestAnimationFrame = (fn) => fn();
  globalThis.location = { protocol: "https:", host: "test" };
  const frames = [];
  let socket, reconnected;
  globalThis.fetch = async () => ({ status: 200 });
  globalThis.WebSocket = class extends EventTarget {
    static OPEN = 1;
    readyState = 1;
    constructor() { super(); socket = this; reconnected?.(); }
    send(frame) { frames.push(JSON.parse(frame)); }
  };
  const feed = (line) => socket.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(line) }));
  const screen = pathToFileURL(web + "/chat-screen.js").href;
  await import(asModule(script("chat.js").replace(screen, asModule(script("chat-screen.js")))));
  const base = load("request-open-question.json");
  const offer = { ...base, respond: { ...base.respond, free_text: true },
    questions: [{ ...base.questions[0], multi_select: true }] };
  const snapshot = (request) => [
    { type: "hello", agent: "claude-code", can_send: true },
    { type: "session.snapshot", state: "blocked", kind: "question" }, request, { type: "session.ready" },
  ].forEach(feed);
  const cards = byId("requests");
  const field = () => walk(cards).nodes.find((n) => n.tag === "textarea");
  const label = offer.questions[0].options[0].label;
  const option = () => buttons(cards).find((b) => b.attrs.role === "checkbox" && walk(b).texts.includes(label));
  snapshot(offer);
  typeAnswer(field(), "draft");
  option().click();
  if (mode === "thread-draft") {
    const reordered = offer.questions.map((q) => ({
      ...Object.fromEntries(Object.entries(q).reverse()),
      options: q.options.map((option) => Object.fromEntries(Object.entries(option).reverse())),
    }));
    feed({ ...offer, method: "hook", questions: reordered });
    assert.equal(field().value, "draft");
    assert.equal(option().attrs["aria-checked"], "true");
    await new Promise((resolve) => {
      reconnected = resolve;
      socket.dispatchEvent(new Event("close"));
    });
    snapshot(offer);
    assert.equal(field().value, "draft");
    assert.equal(option().attrs["aria-checked"], "true");
    assert.deepEqual(frames, []);
    sendButton(cards).click();
    assert.deepEqual(frames[0].answers, [{ question_index: 0, selected: [label], custom_text: "draft" }]);
    feed({ type: "command.result", id: frames[0].id, result: "accepted" });
    snapshot({ ...offer, id: "second" });
    typeAnswer(field(), "unsent");
    option().click();
    snapshot({ ...offer, id: "different" });
    assert.equal(field().value, "");
    assert.equal(option().attrs["aria-checked"], "false");
    assert.deepEqual(frames.map((frame) => frame.request_id), [offer.id]);
  } else if (mode === "thread-gap") {
    // The item of a transcript question can name another question after a reconnect, until the new snapshot confirms it.
    const hello = () => feed({ type: "hello", agent: "claude-code", can_send: true });
    const replay = () => [
      { type: "session.snapshot", state: "blocked", kind: "question" }, { type: "turn.start", turn: 1 },
      { type: "question.open", item: "one", turn: 1, questions: base.questions }, { type: "session.ready" },
    ].forEach(feed);
    const send = () => {
      const nodes = [...roots.values()].flatMap((root) => walk(root).nodes);
      const radio = nodes.find((n) => n.attrs.role === "radio");
      if (radio.attrs["aria-checked"] !== "true") radio.click();
      only(nodes.filter((n) => n.tag === "button" && shownText(n) === "Send answer")).click();
    };
    hello();
    replay();
    await new Promise((resolve) => {
      reconnected = resolve;
      socket.dispatchEvent(new Event("close"));
    });
    hello();
    send();
    assert.deepEqual(frames, []);
    replay();
    send();
    assert.deepEqual(frames.map((frame) => [frame.type, frame.item]), [["question.answer", "one"]]);
  } else {
    for (const order of ["replace-first", "refuse-first"]) {
      sendButton(cards).click();
      const sent = frames.at(-1);
      const next = { ...offer, questions: [{ ...offer.questions[0], question: order }] };
      const refusal = { type: "command.result", id: sent.id, result: "refused", reason: order + "-marker" };
      (order === "replace-first" ? [next, refusal] : [refusal, next]).forEach(feed);
      assert.ok([...roots.values()].some((root) => shownText(root).includes(refusal.reason)));
      const replacement = walk(cards).nodes.find((n) => n.dataset.reqId === next.id);
      assert.ok(!shownText(replacement).includes(refusal.reason));
      assert.equal(field().value, "");
      assert.ok(!field().readOnly);
      if (order === "replace-first") typeAnswer(field(), "second");
    }
  }
} else if (mode === "question-text" || mode === "queued-reload" || mode === "remote-answer" || mode === "remote-recheck") {
  // Replay both inbox sockets: the peek and the fresh snapshot before Send.
  globalThis.window = { addEventListener() {} };
  globalThis.navigator ??= {};
  let reloaded = false;
  globalThis.location = { protocol: "https:", host: "test", reload() { reloaded = true; } };
  navigator.serviceWorker = new EventTarget();
  Object.assign(document, {
    documentElement: { toggleAttribute() {} }, getElementById: () => null, addEventListener() {}, querySelector: () => null,
  });
  const source = script("chat-inbox.js");
  const base = load("request-open-question.json");
  const flush = () => new Promise((resolve) => setImmediate(resolve));
  const remote = mode === "remote-answer" || mode === "remote-recheck";
  const revised = "Which check should we skip?";
  const cases = mode === "remote-recheck" ? [
    { method: "keys", flag: false, change: "form" },
    { method: "keys", flag: false, change: "session" },
    { method: "keys", flag: false, change: "no session", expected: "question.answer" },
    { method: "keys", flag: false, change: "can_send" },
    { method: "keys", flag: false, change: "unstable" },
    { method: "hook", flag: true, agent: "pi", can_send: false, change: "free_text" },
  ] : remote ? [
    { method: "keys", flag: false, can_send: true, expected: "question.answer" },
    { method: "hook", flag: true, agent: "pi", can_send: false, expected: "request.respond" },
    { method: "terminal", flag: false, can_send: false, expected: null },
  ] : ["keys", "hook"].flatMap((method) => [true, false, undefined].map((flag) => ({ method, flag })));
  for (const { method, flag, agent = "claude-code", can_send = true, expected, change } of cases) {
    if (mode === "queued-reload" && (method !== "keys" || !flag)) continue;
    const slot = new NodeStub("div");
    slot.root = true;
    slot.dataset.qSlot = remote ? "fedora/t9" : "t3";
    slot.closest = () => null;
    document.querySelectorAll = () => [slot];
    const request = { ...base, method, respond: { ...base.respond, free_text: flag } };
    let sending = false;
    const frames = [];
    globalThis.WebSocket = class extends EventTarget {
      static OPEN = 1;
      static CLOSED = 3;
      readyState = 1;
      constructor() {
        super();
        queueMicrotask(() => {
          const writable = can_send && !(sending && change === "can_send");
          const questions = sending && change === "form"
            ? [{ ...request.questions[0], question: revised }] : request.questions;
          let session = request.session;
          if (sending && change === "session") session = "session2";
          if (change === "no session") session = sending ? undefined : null;
          if (sending && change === "free_text") request.respond.free_text = false;
          for (const line of [
            { type: "hello", agent, can_send: writable, read_only_reason: writable ? null : "other_machine" },
            { type: "session.snapshot", session, state: "blocked", kind: "question" },
            { type: "question.open", item: "one", questions,
              ...(sending && change === "unstable" ? { item_stable: false } : {}) },
            request, { type: "session.ready" },
          ]) this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(line) }));
        });
      }
      send(frame) {
        const command = JSON.parse(frame);
        frames.push(command);
        const reply = { type: "command.result", id: command.id, result: "refused", reason: "line-break-marker" };
        queueMicrotask(() => this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(reply) })));
      }
      close() { this.readyState = 3; queueMicrotask(() => this.dispatchEvent(new Event("close"))); }
    };
    await import(asModule(source) + "#" + method + flag + change);
    await flush();
    if (remote) {
      if (expected || change) {
        const firstOption = () => buttons(slot).find((b) => b.attrs.role === "radio");
        if (change === "free_text") typeAnswer(walk(slot).nodes.find((n) => n.tag === "textarea"), "draft");
        else firstOption().click();
        const send = sendButton(slot);
        assert.ok(!send.disabled);
        sending = true;
        send.click();
        await flush();
        if (change === "form") assert.ok(shownText(slot).includes(revised));
        if (change === "unstable") assert.ok(walk(slot).nodes.some((n) => n.dataset.qReadonly === "true"));
        if (change === "session") assert.equal(firstOption().attrs["aria-checked"], "false");
        if (change === "free_text") assert.ok(!walk(slot).nodes.some((n) => n.tag === "textarea"));
      } else {
        assert.ok(walk(slot).nodes.some((n) => n.dataset.qReadonly === "true"));
        tapEach(slot);
        await flush();
      }
      assert.deepEqual(frames.map((frame) => frame.type), expected ? [expected] : [], change);
      continue;
    }
    const field = walk(slot).nodes.find((n) => n.tag === "textarea");
    assert.equal(Boolean(field), flag === true);
    const send = sendButton(slot);
    if (mode === "queued-reload") {
      typeAnswer(field, "draft");
      const push = () => navigator.serviceWorker.dispatchEvent(new MessageEvent("message", { data: { type: "chat.oldest" } }));
      push();
      // Wait for the list to update its hold after the refusal, then give it a fresh chance to reload.
      const settled = new Promise((resolve) => {
        document.documentElement.toggleAttribute = () => {
          if (shownText(slot).includes("line-break-marker")) resolve();
        };
      });
      send.click();
      await settled;
      push();
      assert.equal(frames[0].answers[0].custom_text, "draft");
      assert.ok(!reloaded);
      assert.ok(shownText(slot).includes("line-break-marker"));
      assert.equal(field.value, "draft");
      assert.ok(!field.readOnly);
      typeAnswer(field, "corrected");
      await flush();
      assert.deepEqual(frames.map((f) => f.answers[0].custom_text), ["draft"]);
      send.click();
      await flush();
      assert.deepEqual(frames.map((f) => f.answers[0].custom_text), ["draft", "corrected"]);
      continue;
    }
    buttons(slot).find((b) => b.attrs.role === "radio" && walk(b).texts.includes(base.questions[0].options[0].label)).click();
    if (flag) {
      typeAnswer(field, "x".repeat(2001));
      assert.ok(send.disabled);
      typeAnswer(field, "new\nanswer");
    }
    assert.ok(!send.disabled);
    send.click();
    await flush();
    const [frame] = frames;
    if (flag) {
      assert.ok(shownText(slot).includes("line-break-marker"));
      assert.equal(frame.type, "request.respond");
      assert.equal(frame.request_id, request.id);
      assert.equal(frame.session, request.session);
      assert.deepEqual(frame.answers, [{ question_index: 0, selected: [], custom_text: "new\nanswer" }]);
    } else {
      assert.equal(frame.type, "question.answer");
      assert.equal(frame.item, "one");
      assert.deepEqual(frame.answers, [{ question_index: 0, selected: [base.questions[0].options[0].label] }]);
    }
  }
} else if (mode === "non-sendable") {
  const base = hookLine();
  let sent = 0;
  const onRespond = () => { sent += 1; };
  for (const variant of [
    { ...base, method: "terminal" },
    { ...base, status: "unknown" },
    { ...base, arg_truncated: true },
  ]) {
    const card = createRequestCard(variant, { canSend: true, onRespond });
    assert.ok(card);
    tapEach(card);
  }
  assert.equal(sent, 0);
  // The plain hook card sends Allow on its tap, for its own request, and nothing on a later Deny.
  const calls = [];
  const good = createRequestCard(base, { canSend: true, onRespond: (payload) => calls.push(payload) });
  button(good, "Allow").click();
  assert.equal(calls.length, 1);
  assert.deepEqual(answer(calls[0]), { request_id: base.id, session: base.session, decision: "accept" });
  button(good, "Deny").click();
  assert.equal(calls.length, 1);
} else if (mode === "reconnect") {
  const base = hookLine();
  const calls = [];
  const onRespond = (payload) => calls.push(payload);
  // No socket: the status row shows a line and a tap sends nothing, now or after the socket is back.
  const card = createRequestController(base, { canSend: true, onRespond });
  const status = statusRow(card.element);
  assert.equal(shownText(status), "");
  card.setCanSend(false, true);
  assert.notEqual(shownText(status), "");
  button(card.element, "Allow").click();
  button(card.element, "Deny").click();
  assert.equal(calls.length, 0);
  card.setCanSend(true, false);
  assert.equal(shownText(status), "");
  assert.equal(calls.length, 0);
  // A fresh tap after the reconnect sends its own decision one time.
  button(card.element, "Deny").click();
  assert.equal(calls.length, 1);
  assert.deepEqual(answer(calls[0]), { request_id: base.id, session: base.session, decision: "decline" });
  button(card.element, "Allow").click();
  assert.equal(calls.length, 1);
  card.setCanSend(false, true);
  card.setCanSend(true, false);
  button(card.element, "Allow").click();
  assert.equal(calls.length, 1);
  // A new card after a reconnect, for a request whose answer was sent and lost, offers no second send.
  const later = createRequestController(base, { canSend: true, onRespond, prior: { decision: "accept", phase: "lost" } });
  const lostStatus = statusRow(later.element);
  const lostText = shownText(lostStatus);
  assert.notEqual(lostText, "");
  later.setCanSend(false, true);
  assert.equal(shownText(lostStatus), lostText);
  later.setCanSend(true, false);
  button(later.element, "Allow").click();
  button(later.element, "Deny").click();
  assert.equal(calls.length, 1);
} else if (mode === "fold") {
  const hex = "2af6dbbca0f74b318fb78430";
  const wrap = (cmd, h1 = hex, h2 = hex) => [
    `trap '_credsync_${h1}=$?; if [ "$_credsync_${h1}" -ne 0 ]; then printf "\\n[exit %s]\\n" "$_credsync_${h1}"; fi; exit 0' EXIT`,
    "{", cmd, "}", `_credsync_${h2}=$?`, "trap - EXIT",
    `if [ "$_credsync_${h2}" -ne 0 ]; then printf '\\n[exit %s]\\n' "$_credsync_${h2}"; fi`,
    `unset _credsync_${h2}`,
  ].join("\n");
  const payload = "<img src=x onerror=alert(1)><script>pwn()</script>";
  const wrappedArg = wrap(payload);
  assert.equal(parseCredsyncWrapper(wrappedArg)?.command, payload);
  for (const bad of [wrap(payload, hex, "deadbeef"), `${wrappedArg}\necho extra`, wrappedArg.replace("trap - EXIT\n", ""), "echo plain"]) {
    assert.equal(parseCredsyncWrapper(bad), null);
  }
  const base = hookLine();
  const card = createRequestCard({ ...base, arg: wrappedArg, arg_truncated: false });
  const folded = walk(card);
  for (const bad of ["script", "img"]) assert.ok(!folded.tags.includes(bad));
  const unset = `unset _credsync_${hex}`;
  assert.ok(shownText(card).includes(payload));
  assert.ok(!shownText(card).includes(unset));
  folded.nodes.find((n) => n.tag === "button" && n.hidden !== true).click();
  assert.ok(shownText(card).includes(unset));
  assert.ok(shownText(card).includes(payload));
  const cutCard = createRequestCard({ ...base, arg: wrappedArg, arg_truncated: true });
  assert.ok(shownText(cutCard).includes(unset));
  assert.equal(htmlWrites, 0);
}
"""

    def _run_card_check(self, mode):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        result = subprocess.run(
            [node, '--no-warnings', '--input-type=module', '-e', self.CARD_CHECK, str(WEB), str(self.FIXTURE_DIR), mode],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)

    def test_html_or_script_in_tool_or_arg_reaches_thread_and_inbox_as_text(self):
        self._run_card_check('markup')
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
        tool = '<script>window.pwn=1</script>'
        arg = '<img src=x onerror=alert(1)><mark>secret-arg-marker</mark>'
        perm = json.loads((self.FIXTURE_DIR / 'request-open-permission.json').read_text(encoding='utf-8'))
        perm.update(tool=tool, arg=arg)
        page = chat_front.render_inbox(('ok', [{
            'address': 't1', 'name': 'worker-1', 'machine': None, 'space': 'demo', 'agent': 'claude-code',
            'state': 'blocked', 'kind': 'permission', 'chat': 'record', 'can_send': True,
            'requests_state': 'current', 'requests': [perm],
        }]))
        tags, badge_text = [], []

        class BadgeParser(HTMLParser):
            in_badge = False

            def handle_starttag(self, tag, attrs):
                if self.in_badge:
                    tags.append(tag)
                if tag == 'span' and 'inbox-q-badge' in dict(attrs).get('class', '').split():
                    self.in_badge = True

            def handle_endtag(self, tag):
                if tag == 'span' and self.in_badge:
                    self.in_badge = False

            def handle_data(self, data):
                if self.in_badge:
                    badge_text.append(data)

        BadgeParser().feed(page)
        self.assertEqual([], tags)
        self.assertIn(tool, ''.join(badge_text))
        self.assertNotIn(tool, page)
        self.assertNotIn('secret-arg-marker', page)

    def test_remote_inbox_answers_only_on_a_writable_stream_or_a_pi_hook(self):
        self._run_card_check('remote-answer')

    def test_remote_inbox_rechecks_the_form_and_send_right_and_text_offer_before_send(self):
        self._run_card_check('remote-recheck')

    def test_inbox_offers_text_and_sends_it_only_when_claude_request_accepts_it(self):
        self._run_card_check('question-text')

    def test_thread_keeps_text_and_picks_only_for_the_same_offer_across_method_change_and_reconnect(self):
        self._run_card_check('thread-draft')

    def test_thread_shows_a_late_refusal_apart_from_the_replacement_question(self):
        self._run_card_check('thread-result')

    def test_thread_sends_no_answer_between_a_reconnect_and_its_snapshot(self):
        self._run_card_check('thread-gap')

    def test_queued_inbox_reload_waits_for_a_refused_text_answer(self):
        self._run_card_check('queued-reload')

    def test_request_cards_hold_no_control_that_sends_a_frame(self):
        self._run_card_check('no-controls')

    def test_terminal_non_pending_or_cut_permission_card_has_no_sending_control(self):
        self._run_card_check('non-sendable')

    def test_credsync_fold_matches_only_exact_shape_and_keeps_html_as_text(self):
        self._run_card_check('fold')

    def test_tap_with_no_socket_sends_nothing_and_a_lost_answer_is_not_sent_again(self):
        self._run_card_check('reconnect')



# ---------------------------------------------------------------------------
# The serve socket at a path over the limit of a Unix socket address
# ---------------------------------------------------------------------------
SERVER_PROGRAM = Path(__file__).resolve().parents[1] / 'packages/servr/server/servr_server.py'
# The server program with the platform set to macOS after its imports: argv is the server folder, then the arguments
# of the server.
NOT_LINUX = ("import sys; sys.path.insert(0, sys.argv[1]); import servr_server; sys.platform = 'darwin'; "
             "servr_server.main(sys.argv[2:])")


class LongServeSocketTests(unittest.TestCase):
    """A state folder whose serve socket path is over the limit of a Unix socket address (108 bytes on Linux, 104 on
    macOS), with both tailnet keys valid."""

    def setUp(self):
        self.scratch = Scratch(self)
        self.host, self.login = '.'.join(('servr-pwa', 'tail0', 'ts', 'net')), 'owner-login'
        config = self.scratch.home / '.config/tenant-servr/config.json'
        config.write_text(json.dumps({**json.loads(config.read_text()), 'tailnetServeHost': self.host,
                                      'tailnetOwnerLogin': self.login}))
        # An absolute XDG_STATE_HOME that makes the socket path 160 bytes long.
        base = str(self.scratch.base / 'state-')
        state_home = base + 'x' * max(0, 160 - len(os.fsencode(base + '/tenant-servr/serve.sock')))
        self.scratch.env['XDG_STATE_HOME'] = state_home
        self.socket = Path(state_home) / 'tenant-servr/serve.sock'
        self.assertGreater(len(os.fsencode(str(self.socket))), 107)

    def pinned(self, login):
        """The status of one request of the serve host on the socket, connected as tailscaled 1.104.7 connects on
        Linux: the socket file opened with O_PATH beneath its folder, then a connect to /proc/self/fd/<n>."""
        folder = os.open(self.socket.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            pin = os.open(self.socket.name, os.O_PATH | os.O_CLOEXEC, dir_fd=folder)
        finally:
            os.close(folder)
        try:
            return request(self.scratch.port, '/chat/manifest.webmanifest', host=self.host, token=False,
                           headers={'Tailscale-User-Login': login}, unix=f'/proc/self/fd/{pin}')[0]
        finally:
            os.close(pin)

    def server(self, *wrapper):
        """A second server process of this home on a free port, through `wrapper` (python -c code and its first
        argument) or directly; stopped at the end of the test. Returns once its /healthz answers."""
        port = free_port()
        program = list(wrapper) or [str(SERVER_PROGRAM)]
        process = subprocess.Popen([sys.executable, '-B', *program, '--port', str(port)], env=self.scratch.env,
                                   cwd=self.scratch.base, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)

        def stop():
            if process.poll() is None:
                process.terminate()
                process.wait(10)
        self.addCleanup(stop)
        end = time.monotonic() + 30
        while health_pid(port) != process.pid:
            self.assertIsNone(process.poll(), 'the server ended')
            self.assertLess(time.monotonic(), end, 'the server gave no /healthz answer')
            time.sleep(0.05)
        return port

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux binds a long socket path through its folder')
    def test_on_linux_the_owner_passes_on_a_long_socket_path_and_tcp_still_refuses_the_serve_host(self):
        self.scratch.servr_ok('start')
        self.assertEqual(0o600, stat.S_IMODE(os.lstat(self.socket).st_mode))
        self.assertEqual(200, self.pinned(self.login))
        self.assertEqual(403, self.pinned(self.login + 'x'))
        self.assertEqual(403, request(self.scratch.port, '/chat/manifest.webmanifest', host=self.host, token=False,
                                      headers={'Tailscale-User-Login': self.login})[0])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Linux binds a long socket path through its folder')
    def test_on_linux_a_second_server_keeps_the_answering_socket_of_the_first(self):
        self.scratch.servr_ok('start')
        inode = os.lstat(self.socket).st_ino
        self.server()
        self.assertEqual(inode, os.lstat(self.socket).st_ino)
        self.assertEqual(200, self.pinned(self.login))

    def test_off_linux_a_long_socket_path_opens_no_listener_and_tcp_answers(self):
        self.socket.parent.mkdir(mode=0o700, parents=True)
        self.server('-c', NOT_LINUX, str(SERVER_PROGRAM.parent))
        self.assertFalse(os.path.lexists(self.socket))


class OpenQueueTests(unittest.TestCase):
    """The open queue (packages/servr/server/queue_front.py and web/chat-oldest.js): one order of the open items, no
    move while a draft or a send could be lost, and the tap on a notification."""

    NODE_HEAD = """
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const [web, swSource] = process.argv.slice(1);
const { createOldestMover, dropKept, followWorker, keepDraft, readKept } = await import(
  pathToFileURL(`${web}/chat-oldest.js`).href);
const storage = () => {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
  };
};
// The storage of an app window whose first page loaded before: its next page is no cold start.
const started = () => {
  const store = storage();
  createOldestMover({ storage: store, go: () => {} });
  return store;
};
const pane = (address, since) => ({
  key: `pane:${address}:${since}`, type: "pane", since, address, kind: "question", href: `/chat/t/${address}`,
});
const answer = (...items) => ({ v: 1, items });
"""

    HOLD_SCRIPT = NODE_HEAD + """
// The thread page of t2. t1 waits longer than t2.
const state = { draft: true, sending: false };
const moves = [];
const lines = [];
let kept = 0;
const mover = createOldestMover({
  address: "t2", storage: started(), busy: () => state.sending, held: () => state.draft || state.sending,
  keep: () => { kept += 1; }, go: (href) => moves.push(href), show: (item) => lines.push(item ? item.address : null),
});
const t1 = pane("t1", 1000);
const t2 = pane("t2", 1500);
mover.update(answer(t1, t2));
assert.deepEqual(moves, []);
// A new item comes in while the composer holds a draft: no move, and the line names the oldest item.
mover.update(answer(t1, t2, pane("t3", 2000)));
assert.deepEqual(moves, []);
assert.equal(lines.at(-1), "t1");
// The draft is cleared: the move follows, to the oldest item.
state.draft = false;
mover.check();
assert.deepEqual(moves, ["/chat/t/t1"]);
assert.equal(kept, 0);

// A send in flight holds the move, also after a tap on the line. The move follows the end of the send, and the tap
// keeps the draft first.
const state2 = { draft: true, sending: true };
const moves2 = [];
let kept2 = 0;
const mover2 = createOldestMover({
  address: "t2", storage: started(), busy: () => state2.sending, held: () => state2.draft || state2.sending,
  keep: () => { kept2 += 1; }, go: (href) => moves2.push(href),
});
mover2.update(answer(t1, t2));
mover2.update(answer(t1, t2, pane("t3", 2000)));
mover2.tap();
assert.deepEqual(moves2, []);
state2.sending = false;
mover2.check();
assert.deepEqual(moves2, ["/chat/t/t1"]);
assert.equal(kept2, 1);

// A draft that this thread kept at an earlier tap, and that the page did not restore yet, holds the move as well.
const store3 = started();
keepDraft("t2", { text: "kept" }, store3);
const moves3 = [];
const mover3 = createOldestMover({ address: "t2", storage: store3, go: (href) => moves3.push(href) });
mover3.update(answer(t2));
mover3.update(answer(t1, t2));
assert.deepEqual(moves3, []);
// The page restored it.
dropKept("t2", store3);
mover3.check();
assert.deepEqual(moves3, ["/chat/t/t1"]);

// A kept draft that the page can no longer restore on this load (the thread ended) holds nothing, and it stays kept.
const store4 = started();
keepDraft("t2", { text: "kept" }, store4);
const page4 = { returns: true };
const moves4 = [];
const mover4 = createOldestMover({
  address: "t2", storage: store4, keptReturns: () => page4.returns, go: (href) => moves4.push(href),
});
mover4.update(answer(t2));
mover4.update(answer(t1, t2));
assert.deepEqual(moves4, []);
page4.returns = false;
mover4.check();
assert.deepEqual(moves4, ["/chat/t/t1"]);
assert.deepEqual(readKept("t2", store4), { text: "kept" });
"""

    TAP_SCRIPT = NODE_HEAD + """
// The service worker: a tap focuses an open Chatr page and asks it for the oldest item; it names no item.
const origin = "http://servr.test";
const run = async (clients) => {
  const handlers = {};
  const opened = [];
  const fakeSelf = {
    location: { origin },
    addEventListener: (type, handler) => { handlers[type] = handler; },
    skipWaiting: () => {},
    registration: { showNotification: async () => {} },
    clients: { claim: async () => {}, matchAll: async () => clients, openWindow: async (url) => { opened.push(url); } },
  };
  new Function("self", swSource)(fakeSelf);
  let done = null;
  // The notification of the newer pane t3.
  handlers.notificationclick({ notification: { tag: "pane:t3", close: () => {} }, waitUntil: (p) => { done = p; } });
  await done;
  return opened;
};
// An open page that follows the service worker: it moves to the oldest open item (t1), not to t3, whose notification
// the owner tapped.
const worker = new EventTarget();
const moves = [];
const mover = createOldestMover({ inbox: true, storage: started(), go: (href) => moves.push(href) });
followWorker(mover, worker);
mover.update(answer(pane("t1", 1000), pane("t3", 2000)));
assert.deepEqual(moves, []);
let focused = 0;
const thread = {
  url: `${origin}/chat/t/t3`,
  focus: async () => { focused += 1; },
  postMessage: (data) => worker.dispatchEvent(new MessageEvent("message", { data })),
};
assert.deepEqual(await run([thread]), []);
assert.equal(focused, 1);
assert.deepEqual(moves, ["/chat/t/t1"]);
assert.deepEqual(await run([]), [`${origin}/chat`]);
// A new window (openWindow of /chat) is a cold start: its first answer moves to t1 as well.
const moves2 = [];
const cold = createOldestMover({ inbox: true, storage: storage(), go: (href) => moves2.push(href) });
cold.update(answer(pane("t1", 1000), pane("t3", 2000)));
assert.deepEqual(moves2, ["/chat/t/t1"]);
"""

    # A tap on the line of the open queue shows a pane that the page does not have, in a new block.
    PLACE_SCRIPT = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [web] = process.argv.slice(1);
class Item {
  constructor(name, data = {}, children = []) {
    this.names = name.split(" ");
    this.dataset = data;
    this.children = [];
    this.append(...children);
  }
  get isConnected() { return this === body || Boolean(this.parent?.isConnected); }
  get nextElementSibling() { return this.parent.children[this.parent.children.indexOf(this) + 1] ?? null; }
  getAttribute() { return null; }
  // The selectors of the script: classes, and data attributes with or without a value.
  matches(selector) {
    const [names, ...attributes] = selector.split("[");
    return names.split(".").filter(Boolean).every((name) => this.names.includes(name)) && attributes.every((part) => {
      const [, key, value] = part.match(/^data-([a-z-]+)(?:="(.*)")?]$/);
      const found = this.dataset[key.replace(/-(.)/g, (_all, letter) => letter.toUpperCase())];
      return value === undefined ? found !== undefined : found === value;
    });
  }
  closest(selector) { return this.matches(selector) ? this : this.parent?.closest(selector) ?? null; }
  querySelectorAll(selector) {
    return this.children.flatMap((child) => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
  insert(at, items) {
    for (const item of items) item.parent = this;
    this.children.splice(at, 0, ...items);
  }
  append(...items) { this.insert(this.children.length, items); }
  prepend(...items) { this.insert(0, items); }
  before(item) { this.parent.insert(this.parent.children.indexOf(this), [item]); }
  after(item) { this.parent.insert(this.parent.children.indexOf(this) + 1, [item]); }
  remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  replaceChildren() { this.children = []; }
  copy() { return new Item(this.names.join(" "), { ...this.dataset }, this.children.map((child) => child.copy())); }
  scrollIntoView() {}
}
// A block: "@m" is the machine m, "" is Other, and another name is a space. Each block has one row.
const block = (name) => new Item("space-block", name.startsWith("@") ? { machine: name.slice(1) } : { space: name },
  [new Item("pane-list", {}, [new Item("pane-row is-waiting", { address: "row-" + name })])]);
const list = (names) => new Item("inbox-pad", {}, names.length ? names.map(block) : [new Item("inbox-empty")]);
const body = new Item("body");
let fresh;
globalThis.window = { addEventListener() {} };
globalThis.location = { protocol: "https:", host: "test" };
globalThis.CSS = { escape: (value) => value };
globalThis.fetch = async () => ({ ok: true, text: async () => "" });
globalThis.DOMParser = class { parseFromString() { return fresh; } };
globalThis.document = {
  documentElement: { toggleAttribute() {} }, addEventListener() {}, getElementById: () => null,
  querySelector: (selector) => body.querySelector(selector), querySelectorAll: (selector) => body.querySelectorAll(selector),
  importNode: (item) => item.copy(),
};
// The script with its queue module replaced: the test makes the tap.
const asModule = (source) => "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const queue = asModule(`export const markSeek = () => {}, revealItem = () => {};
  export const mountOldest = (options) => { globalThis.queue = options; return { check() {} }; };`);
await import(asModule(readFileSync(`${web}/chat-inbox.js`, "utf8")
  .replace("/static/chat-oldest.js", queue).replaceAll('"/static/', '"' + pathToFileURL(web + "/").href)));

for (const [page, next, added, expected] of [
  [["a", "c"], ["a", "b", "c"], "b", ["a", "b", "c"]],
  [["a"], ["a", "b"], "b", ["a", "b"]],
  [["@m", ""], ["a", "@m", ""], "a", ["a", "@m", ""]],
  // The fresh list no longer has the machine: the new space still comes before it.
  [["a", "@gone", ""], ["a", "b", ""], "b", ["a", "b", "@gone", ""]],
  [["a", ""], ["a", "@m", ""], "@m", ["a", "@m", ""]],
  [[], ["a"], "a", ["a"]],
]) {
  body.replaceChildren();
  body.append(list(page));
  const kept = body.querySelectorAll(".pane-row");
  fresh = new Item("html", {}, [list(next)]);
  await globalThis.queue.revealInPlace({ type: "pane", address: "row-" + added });
  const blocks = body.querySelector(".inbox-pad").children;
  assert.deepEqual(blocks.map((item) => item.dataset.machine === undefined ? item.dataset.space : "@" + item.dataset.machine), expected);
  assert.deepEqual(body.querySelectorAll(".pane-row").map((row) => row.dataset.address), expected.map((name) => "row-" + name));
  assert.ok(kept.every((row) => row.isConnected));
}
"""

    def setUp(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
            import queue_front
        self.chat_front, self.queue_front = chat_front, queue_front

    def node(self, script, *args):
        node = shutil.which('node')
        if node is None:
            self.skipTest('node is absent')
        result = subprocess.run([node, '--no-warnings', '--input-type=module', '-e', script, str(WEB), *args],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(0, result.returncode, result.stderr)

    @staticmethod
    def surface(*labels):
        components = {'root': {'id': 'root', 'component': 'Column', 'children': ['left']},
                      'left': {'id': 'left', 'component': 'Column', 'children': [f'open_text_{x}' for x in labels]}}
        for label in labels:
            components[f'open_text_{label}'] = {'id': f'open_text_{label}', 'component': 'Text', 'text': label}
        return [('owner-tasks:t1', components)]

    @staticmethod
    def panes(*addresses):
        return [{'address': a, 'state': 'blocked', 'kind': 'question', 'chat': 'record', 'space': 'work',
                 'role': 'worker'} for a in addresses]

    def test_the_oldest_item_comes_first_and_the_same_time_keeps_the_page_order(self):
        now = [1000.0]

        class Push:
            def enabled(self):
                return True

            def has_subscriptions(self):
                return True

        queue = self.queue_front.OpenQueue(None, push=Push(), clock=lambda: now[0])
        queue.sync()
        self.addCleanup(queue.stop)

        def order():
            return [item.get('label') or item.get('address') for item in queue.items()]

        # The first look at each source: one time for all, so the order of the page: the rail rows (row A before row
        # D), then the panes.
        queue.observe_list(self.panes('t5'))
        queue.observe_rail(self.surface('A', 'D'), connected=True, synced=True)
        self.assertEqual(['A', 'D', 't5'], order())
        # An older pane comes before a newer rail row.
        now[0] = 1010.0
        queue.observe_list(self.panes('t5', 't6'))
        now[0] = 1020.0
        queue.observe_rail(self.surface('A', 'D', 'E'), connected=True, synced=True)
        self.assertEqual(['A', 'D', 't5', 't6', 'E'], order())
        # And the reverse: an older rail row comes before a newer pane.
        now[0] = 1030.0
        queue.observe_rail(self.surface('A', 'D', 'E', 'F'), connected=True, synced=True)
        now[0] = 1040.0
        queue.observe_list(self.panes('t7', 't5', 't6'))
        self.assertEqual(['A', 'D', 't5', 't6', 'E', 'F', 't7'], order())

    def test_no_move_while_a_draft_or_a_send_could_be_lost_and_the_move_after_it_ends(self):
        self.node(self.HOLD_SCRIPT)

    def test_a_new_block_of_the_inbox_comes_in_at_its_place_in_the_fresh_list(self):
        self.node(self.PLACE_SCRIPT)

    def test_a_notification_tap_opens_the_oldest_item_also_when_a_newer_item_caused_it(self):
        self.node(self.TAP_SCRIPT, self.chat_front.SW_JS.decode('utf-8'))


class ChatApiTests(unittest.TestCase):
    """SV1 GET /chat/api/list and SV2 GET /chat/api/hello: admission, fixture parity, requests and no-leak rules."""

    FIXTURE_DIR = Path(__file__).with_name('fixtures') / 'chat-api'
    REQ_FIXTURES = Path(__file__).with_name('fixtures') / 'chat-requests'
    BRIDGE = (
        'import json, os, sys\n'
        'from pathlib import Path\n'
        'root = Path(sys.argv[0]).parent\n'
        # No O_CREAT: the test creates each log before Servr starts; a late write adds no entry to a folder in removal.
        'try:\n'
        '    fd = os.open(root / "calls.jsonl", os.O_WRONLY | os.O_APPEND)\n'
        'except FileNotFoundError:\n'
        '    fd = None\n'
        'if fd is not None:\n'
        '    with os.fdopen(fd, "ab") as handle:\n'
        '        handle.write((json.dumps({"argv": sys.argv[1:]}) + "\\n").encode("utf-8"))\n'
        'mode = (root / "mode").read_text(encoding="utf-8").strip() if (root / "mode").exists() else "ok"\n'
        'if mode == "no_core":\n'
        '    print(json.dumps({"type": "error", "code": "no_core", "text": "down", "fatal": True}))\n'
        '    sys.exit(1)\n'
        'print((root / "list-out.json").read_text(encoding="utf-8"))\n'
    )

    def setUp(self):
        self.scratch = Scratch(self)
        self.port = self.scratch.port
        self.tools = self.scratch.base / 'tools'
        self.tools.mkdir()
        (self.tools / 'calls.jsonl').touch()
        self.bridge = self.tools / 'herdr-chat-bridge'
        self.bridge.write_text(f'#!{sys.executable}\n' + self.BRIDGE, encoding='utf-8')
        self.bridge.chmod(0o755)
        self.list_doc = {'v': 1, 'terminals': [
            {'address': 't1', 'name': 'demo-coordinator-1', 'machine': None, 'space': 'demo', 'role': 'coordinator',
             'coordinator': None, 'agent': 'claude-code', 'state': 'idle', 'kind': None, 'chat': 'record',
             'can_send': True, 'title': 'Demo coordinator', 'cwd': '/private-root/work/demo',
             'msg': 'secret-msg-marker', 'transcript': 'secret-transcript-marker',
             'requests_state': 'current', 'requests': [
                 {'v': 1, 'type': 'request.open', 'id': 'req_stale', 'session': None, 'kind': 'question',
                  'status': 'pending', 'method': 'terminal', 'summary': 'secret-stale-marker', 'questions': []}]},
            {'address': 't2', 'name': 'demo-worker-1', 'machine': None, 'space': 'demo', 'role': 'worker',
             'coordinator': 't1', 'agent': 'claude-code', 'state': 'blocked', 'kind': 'question', 'chat': 'record',
             'can_send': True, 'title': 'Demo worker', 'cwd': '/private-root/work/demo',
             'requests_state': 'current', 'requests': [
                 {**json.loads((self.REQ_FIXTURES / 'request-open-question.json').read_text(encoding='utf-8')),
                  'extra_leak': 'secret-extra-marker'}]},
            {'address': 't3', 'name': None, 'machine': None, 'space': 'demo', 'role': None, 'coordinator': None,
             'agent': None, 'state': None, 'kind': None, 'chat': 'none', 'can_send': False, 'title': 'shell',
             'cwd': '/private-root/work/demo', 'requests': [], 'requests_state': 'current'},
            {'address': 'otherhost/t2a', 'name': 'remote-demo-coordinator-1', 'machine': 'otherhost',
             'space': 'remote-demo', 'role': 'coordinator', 'coordinator': None, 'agent': 'claude-code',
             'state': 'blocked', 'kind': 'permission', 'chat': 'record', 'can_send': True,
             'title': 'Remote demo coordinator', 'cwd': '/private-root/work/remote-demo',
             'requests_state': 'current', 'requests': [
                 {**json.loads((self.REQ_FIXTURES / 'request-open-permission.json').read_text(encoding='utf-8')),
                  'method': 'hook', 'arg': 'secret-arg-marker',
                  'respond': {'decisions': ['accept', 'decline'], 'free_text': False}}]},
            {'address': 'otherhost/t2b', 'name': 'hidden-worker-marker', 'machine': 'otherhost',
             'space': 'remote-demo', 'role': 'worker', 'coordinator': 'otherhost/t2a', 'agent': 'claude-code',
             'state': 'idle', 'kind': None, 'chat': 'record', 'can_send': False, 'title': 'Hidden worker',
             'cwd': '/private-root/work/remote-demo', 'requests': [], 'requests_state': 'current'},
        ]}
        (self.tools / 'list-out.json').write_text(json.dumps(self.list_doc), encoding='utf-8')
        self.scratch.env['PATH'] = f'{self.tools}:' + self.scratch.env['PATH']
        self.host = '.'.join(('servr-api', 'tail0', 'ts', 'net'))
        self.login = 'owner-login'
        cfg = self.scratch.home / '.config/tenant-servr/config.json'
        cfg.write_text(json.dumps({**json.loads(cfg.read_text(encoding='utf-8')),
                                   'tailnetServeHost': self.host, 'tailnetOwnerLogin': self.login}), encoding='utf-8')
        self.scratch.servr_ok('start')
        self.session = {'Cookie': cookie_of(log_in(self.port, stored_key(self.scratch, None, 'file'))[1])}
        self.owner = {'Tailscale-User-Login': self.login}

    def calls(self):
        path = self.tools / 'calls.jsonl'
        return [json.loads(line)['argv'] for line in path.read_text(encoding='utf-8').splitlines() if line] if path.exists() else []

    def test_chat_api_admission_extra_cases_and_no_bridge_on_refusal(self):
        foreign_host = 'example' + '.invalid'
        foreign_origin = 'http://' + foreign_host
        for path in ('/chat/api/list', '/chat/api/hello'):
            for expected, kwargs in (
                (403, {'host': foreign_host, 'token': False}),
                (403, {'headers': {**self.session, 'Sec-Fetch-Site': 'cross-site'}, 'token': False}),
                (403, {'host': self.host, 'headers': self.owner, 'token': False}),
                (403, {'host': self.host, 'headers': {'Tailscale-User-Login': 'other'}, 'token': False, 'unix': self.scratch.socket}),
                (403, {'host': self.host, 'headers': {**self.owner, 'Origin': foreign_origin}, 'token': False, 'unix': self.scratch.socket}),
            ):
                with self.subTest(path=path, expected=expected, kwargs=kwargs):
                    self.assertEqual(expected, request(self.port, path, **kwargs)[0])
        self.assertEqual(405, request(self.port, '/chat/api/hello', method='POST', headers=self.session, token=False)[0])
        self.assertEqual([], self.calls())
        local_origin = f'http://127.0.0.1:{self.port}'
        tailnet_origin = 'https://' + self.host
        self.assertEqual(200, request(self.port, '/chat/api/list', headers=self.session, token=False)[0])
        for path in ('/chat/api/list', '/chat/api/hello'):
            self.assertEqual(200, request(self.port, path, headers={**self.session, 'Origin': local_origin}, token=False)[0])
            self.assertEqual(200, request(self.port, path, token=True)[0])
            self.assertEqual(200, request(self.port, path, host=self.host, headers={**self.owner, 'Origin': tailnet_origin},
                                          token=False, unix=self.scratch.socket)[0])

    def test_chat_api_list_and_hello_match_fixtures_and_omit_unshown_agent_text(self):
        status, headers, raw_list = request(self.port, '/chat/api/list', host=self.host, headers=self.owner,
                                            token=False, unix=self.scratch.socket)
        self.assertEqual(200, status)
        self.assertEqual('application/json', headers.get('content-type'))
        self.assertEqual('no-store', headers.get('cache-control'))
        expected_list = json.loads((self.FIXTURE_DIR / 'list.json').read_text(encoding='utf-8'))
        actual_list = json.loads(raw_list.decode('utf-8'))
        self.assertIsInstance(actual_list.get('fetched_at'), str)
        self.assertRegex(actual_list['fetched_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertIs(int, type(actual_list.get('age_seconds')))
        self.assertGreaterEqual(actual_list['age_seconds'], 0)
        self.assertIs(False, actual_list.get('refreshing'))
        self.assertIs(False, actual_list.get('refresh_failed'))
        actual_list['fetched_at'] = expected_list['fetched_at']
        actual_list['age_seconds'] = expected_list['age_seconds']
        self.assertEqual(expected_list, actual_list)
        list_text = raw_list.decode('utf-8')
        for forbidden in ('secret-arg-marker', 'secret-msg-marker', 'secret-transcript-marker',
                          'secret-stale-marker', 'secret-extra-marker', 'hidden-worker-marker', 'private-root', '"arg"'):
            self.assertNotIn(forbidden, list_text)
        status, headers, raw_hello = request(self.port, '/chat/api/hello', host=self.host, headers=self.owner,
                                             token=False, unix=self.scratch.socket)
        self.assertEqual(200, status)
        self.assertEqual('application/json', headers.get('content-type'))
        expected_hello = json.loads((self.FIXTURE_DIR / 'hello.json').read_text(encoding='utf-8'))
        self.assertEqual(expected_hello, json.loads(raw_hello.decode('utf-8')))

    def test_chat_api_requests_sanitization_and_bridge_error_paths(self):
        server_dir = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')
        with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import chat_front
        pi_req = json.loads((self.REQ_FIXTURES / 'request-open-question-pi.json').read_text(encoding='utf-8'))
        auth_req = json.loads((self.REQ_FIXTURES / 'request-open-auth.json').read_text(encoding='utf-8'))
        bad_req = {**pi_req, 'id': 'bad id with spaces'}
        hidden_req = {**pi_req, 'id': 'req_hidden_1', 'ui_visible': False}
        model = chat_front.inbox_model([
            {'address': 't1', 'name': 'pi-1', 'machine': None, 'space': 'demo', 'agent': 'pi', 'state': 'blocked',
             'kind': 'question', 'chat': 'record', 'can_send': True, 'title': '', 'cwd': '/secret-prefix/work/demo',
             'requests_state': 'current', 'requests': [pi_req, bad_req, hidden_req]},
            {'address': 't2', 'name': 'auth-1', 'machine': None, 'space': 'demo', 'agent': 'claude-code', 'state': 'blocked',
             'kind': 'auth', 'chat': 'record', 'can_send': True, 'title': None, 'cwd': None,
             'requests_state': 'current', 'requests': [{**auth_req, 'summary': 'secret-auth-marker'}]},
            {'address': 't3', 'name': 'stale-1', 'machine': None, 'space': 'demo', 'agent': 'claude-code', 'state': 'blocked',
             'kind': 'question', 'chat': 'record', 'can_send': True, 'requests_state': 'unknown', 'requests': [pi_req]},
        ])
        rows = {row['address']: row for row in model['groups'][0]['rows']}
        self.assertNotIn('secret-prefix', json.dumps(model))
        self.assertEqual([pi_req['id']], [req['id'] for req in rows['t1']['requests']])
        self.assertEqual(pi_req['item'], rows['t1']['requests'][0]['item'])
        self.assertTrue(rows['t1']['requests'][0]['respond']['free_text'])
        self.assertEqual([auth_req['id']], [req['id'] for req in rows['t2']['requests']])
        self.assertNotIn('secret-auth-marker', json.dumps(model))
        self.assertEqual([], rows['t3']['requests'])
        self.assertIn('owner_rail', chat_front.hello_payload(rail_enabled=True)['features'])
        self.assertNotIn('owner_rail', chat_front.hello_payload(rail_enabled=False)['features'])
        # Bridge error -> 502 with bridge error code (cache is cold in this test).
        (self.tools / 'mode').write_text('no_core', encoding='utf-8')
        status, _, body = request(self.port, '/chat/api/list', headers=self.session, token=False)
        self.assertEqual(502, status)
        self.assertEqual('no_core', json.loads(body)['error']['code'])
        # Missing bridge -> list gives 503 bridge_missing, hello stays 200 with bridge_installed=False.
        self.bridge.unlink()
        status, _, body = request(self.port, '/chat/api/list', headers=self.session, token=False)
        self.assertEqual(503, status)
        self.assertEqual('bridge_missing', json.loads(body)['error']['code'])
        status, _, body = request(self.port, '/chat/api/hello', headers=self.session, token=False)
        self.assertEqual(200, status)
        self.assertIs(False, json.loads(body)['bridge_installed'])


class ChatAppShellContractTests(unittest.TestCase):
    def _source_hash(self):
        servr, _ = server_modules()
        return servr.app_build.source_hash()

    def test_chat_app_page_has_the_chat_policy_the_head_of_each_host_the_worker_and_the_version(self):
        src_hash = self._source_hash()
        head = ('<meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1" />'
                '<script src="/static/theme.js"></script><link rel="stylesheet" href="/static/theme.css" />'
                '<title>Servr</title>')
        worker = b'self.addEventListener("push", () => {});\n'
        server, _, (expected_hash, _, _) = start_with_app(
            self, ['chat'], src_hash, extra_assets={'service-worker.js': worker}, head=head)

        def get(path, address, sign_in='session', headers=None):
            return server.send({'path': path, 'method': 'GET', 'address': address,
                                'sign_in': 'owner' if address == 'serve' and sign_in == 'session' else sign_in,
                                'headers': {'Accept-Encoding': 'identity', **(headers or {})}, 'expect': {}})

        pages = {}
        for address in ('loopback', 'public', 'serve'):
            status, headers, body, _ = get('/chat', address)
            pages[address] = body.decode('utf-8')
            self.assertEqual((200, src_hash), (status, headers.get('x-servr-app-version')), address)
            self.assertIn('no-store', {part.strip().lower() for part in headers['cache-control'].split(',')}, address)
            csp = headers.get('content-security-policy') or ''
            self.assertIn(expected_hash, csp, address)
            for part in ("img-src 'self'", "worker-src 'self'", "manifest-src 'self'"):
                self.assertIn(part, csp, address)
            text = pages[address]
            self.assertIn('build-one', text)
            self.assertRegex(text, r'<script\b[^>]*\ssrc="/static/chat-theme\.js\?v=[0-9a-f]+"')
            self.assertNotIn('/static/theme.js', text)
            self.assertIn('interactive-widget=resizes-content', text)
            self.assertIn('<meta name="theme-color" content="#1a1446">', text)
            self.assertIn('<title>Herdr</title>', text)
        for address in ('loopback', 'serve'):
            self.assertIn('/chat/manifest.webmanifest', pages[address])
            self.assertIn('/chat/host.css', pages[address])
        self.assertNotIn('/chat/manifest.webmanifest', pages['public'])
        self.assertNotIn('/chat/host.css', pages['public'])
        self.assertIn('<meta name="servr-band" content="none">', pages['serve'])
        self.assertNotIn('servr-band', pages['loopback'])

        # The other sections keep PAGE_POLICY: the Chatr policy is by section.
        status, headers, _, _ = get('/travelr', 'loopback')
        self.assertNotIn("worker-src", headers.get('content-security-policy') or '')

        # The worker of the build on the worker path, with its scope; the public origin still has no worker.
        for address in ('loopback', 'serve'):
            status, headers, body, _ = get('/chat/sw.js', address)
            self.assertEqual((200, worker, '/chat', 'no-cache', src_hash),
                             (status, body, headers.get('service-worker-allowed'), headers.get('cache-control'),
                              headers.get('x-servr-app-version')), address)
        self.assertEqual(404, get('/chat/sw.js', 'public')[0])

        # The reads of the Chatr page answer on the serve host with the owner login only, with the build version.
        for path in ('/api/v1/session', '/api/v1/chat/terminals'):
            for address in ('loopback', 'public', 'serve'):
                status, headers, _, _ = get(path, address)
                self.assertEqual((200, src_hash), (status, headers.get('x-servr-app-version')), (path, address))
            status, headers, _, _ = get(path, 'serve', sign_in='none')
            self.assertEqual((403, None), (status, headers.get('x-servr-app-version')), path)
            status, headers, _, _ = get(path, 'loopback', sign_in='none')
            self.assertEqual((401, None), (status, headers.get('x-servr-app-version')), path)
        # The build files on the serve host: the owner login only; the Travelr and Artifactr reads stay closed there.
        status, headers, _, _ = get('/_app/immutable/entry/start.js', 'serve')
        self.assertEqual((200, 'public, max-age=31536000, immutable'), (status, headers.get('cache-control')))
        self.assertEqual(403, get('/_app/immutable/entry/start.js', 'serve', sign_in='none')[0])
        for path in ('/travelr', '/artifactr', '/api/v1/travelr/summary', '/api/v1/artifactr/items'):
            self.assertEqual(404, get(path, 'serve')[0], path)
        self.assertEqual(['chat'], json.loads(get('/api/v1/session', 'serve')[2])['appPages'])

        # Rollback: no `chat` in appPages gives the classic inbox and the classic worker SW_JS again.
        classic, _, _ = start_with_app(self, ['travelr'], src_hash, extra_assets={'service-worker.js': worker},
                                       head=head)
        status, headers, body, _ = classic.send({'path': '/chat', 'method': 'GET', 'address': 'loopback',
                                                 'sign_in': 'session', 'expect': {}})
        self.assertEqual((200, 'no-store', None), (status, headers.get('cache-control'),
                                                   headers.get('x-servr-app-version')))
        self.assertIn(b'chat-inbox-view', body)
        status, _, body, _ = classic.send({'path': '/chat/sw.js', 'method': 'GET', 'address': 'loopback',
                                           'sign_in': 'session', 'expect': {}})
        self.assertEqual(200, status)
        self.assertIn(b'Stores no cache and no pane text', body)

    def test_a_build_page_with_another_head_gives_the_classic_inbox(self):
        src_hash = self._source_hash()
        server, _, _ = start_with_app(self, ['chat'], src_hash)
        status, headers, body, _ = server.send({'path': '/chat', 'method': 'GET', 'address': 'loopback',
                                                'sign_in': 'session', 'expect': {}})
        self.assertEqual((200, 'no-store'), (status, headers.get('cache-control')))
        self.assertIn(b'chat-inbox-view', body)


def _stale_terminal(address, name):
    return {'address': address, 'name': name, 'machine': None, 'space': 'demo', 'agent': 'claude-code',
            'state': 'idle', 'kind': None, 'chat': 'record', 'can_send': True}


class ChatStaleResultTests(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(sys, 'dont_write_bytecode', True), \
             mock.patch.object(sys, 'path', [LAST_RESULT_SERVER_DIR] + sys.path):
            import chat_front
            import last_result
        self.last_result, self.chat_front = last_result, chat_front

    def test_stale_answer_does_not_wait_for_running_refresh(self):
        clock = FakeClock()
        chat_started, chat_release = threading.Event(), threading.Event()
        chat_calls = [0]

        def slow_chat():
            chat_calls[0] += 1
            if chat_calls[0] == 1:
                return 'ok', [_stale_terminal('t1', 'pane-v1')]
            chat_started.set()
            chat_release.wait(timeout=5)
            return 'ok', [_stale_terminal('t2', 'pane-v2')]

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=2, runner=slow_chat, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)
        self.addCleanup(chat_release.set)

        first = terminals.body()
        self.assertIn('pane-v1', first)
        self.assertEqual(1, chat_calls[0])

        clock.advance(5)
        stale = terminals.body()
        self.assertTrue(chat_started.wait(timeout=60))
        self.assertFalse(chat_release.is_set())
        self.assertIn('pane-v1', stale)
        self.assertNotIn('pane-v2', stale)

        chat_release.set()
        self.assertTrue(terminals._cache.wait_idle(timeout=60))
        updated = terminals.body()
        self.assertIn('pane-v2', updated)

    def test_old_result_shows_result_age_not_request_time(self):
        clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_utc = self.last_result.utc_text(clock.wall)
        release = threading.Event()
        chat_calls = [0]

        def chat_runner():
            chat_calls[0] += 1
            if chat_calls[0] == 1:
                return 'ok', [_stale_terminal('t1', 'pane-v1')]
            release.wait(timeout=5)
            return 'ok', [_stale_terminal('t1', 'pane-v1')]

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=2, runner=chat_runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)
        self.addCleanup(release.set)

        terminals.body()
        clock.advance(125)
        request_utc = self.last_result.utc_text(clock.wall)
        self.assertNotEqual(original_utc, request_utc)

        body = terminals.body()
        by_id = elements_by_id(body)
        self.assertIn('inbox-age', by_id)
        self.assertEqual('125', by_id['inbox-age'].get('data-age-seconds'))
        self.assertEqual(original_utc, by_id['inbox-age'].get('data-fetched-at'))
        self.assertNotIn(request_utc, body)

    def test_failed_refresh_keeps_last_result_and_old_age_and_reports_failure(self):
        clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_utc = self.last_result.utc_text(clock.wall)
        chat_phase = [0]

        def chat_runner():
            chat_phase[0] += 1
            if chat_phase[0] == 1:
                return 'ok', [_stale_terminal('t1', 'pane-kept')]
            if chat_phase[0] == 2:
                return 'err', self.chat_front.list_failure()
            return 'ok', [_stale_terminal('t2', 'pane-recovered')]

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=20, runner=chat_runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)

        terminals.body()
        clock.advance(90)
        terminals.body()
        self.assertTrue(terminals._cache.wait_idle(timeout=60))

        clock.advance(10)
        after_fail = terminals.body()
        by_id = elements_by_id(after_fail)
        self.assertIn('pane-kept', after_fail)
        self.assertIn('inbox-refresh-error', by_id)
        self.assertEqual('100', by_id['inbox-age'].get('data-age-seconds'))
        self.assertEqual(original_utc, by_id['inbox-age'].get('data-fetched-at'))
        self.assertEqual(2, chat_phase[0])

        clock.advance(15)
        terminals.body()
        self.assertTrue(terminals._cache.wait_idle(timeout=60))
        recovered_utc = self.last_result.utc_text(clock.wall)
        after_recover = terminals.body()
        by_id = elements_by_id(after_recover)
        self.assertIn('pane-recovered', after_recover)
        self.assertNotIn('inbox-refresh-error', by_id)
        self.assertEqual('0', by_id['inbox-age'].get('data-age-seconds'))
        self.assertEqual(recovered_utc, by_id['inbox-age'].get('data-fetched-at'))
        self.assertEqual(3, chat_phase[0])

    def test_only_one_refresh_runs_at_a_time(self):
        clock = FakeClock()
        started, release = threading.Event(), threading.Event()
        lock = threading.Lock()
        active = [0]
        peak = [0]
        calls = [0]

        def run(*_args):
            with lock:
                calls[0] += 1
                call_num = calls[0]
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            try:
                if call_num > 1:
                    started.set()
                    release.wait(timeout=5)
                return 'ok', [_stale_terminal('t1', f'v{call_num}')]
            finally:
                with lock:
                    active[0] -= 1

        subject = self.chat_front.Terminals(
            lambda _line: None, ttl=2, runner=run, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(subject.stop)
        self.addCleanup(release.set)

        subject.body()
        self.assertEqual(1, calls[0])
        clock.advance(120)

        barrier = threading.Barrier(8)
        results = []
        errors = []

        def reader():
            try:
                barrier.wait(timeout=60)
                results.append(subject.body())
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=reader) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual([], errors)
        self.assertEqual(8, len(results))
        self.assertTrue(started.wait(timeout=60))
        self.assertFalse(release.is_set())
        self.assertEqual(1, peak[0])
        self.assertEqual(2, calls[0])

        release.set()
        self.assertTrue(subject._cache.wait_idle(timeout=60))

    def test_warm_cache_returns_bridge_missing_when_bridge_program_is_removed(self):
        clock = FakeClock()
        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=60, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)

        with mock.patch.object(self.chat_front, 'program', return_value='/fake/herdr-chat-bridge'), \
             mock.patch.object(self.chat_front.Terminals, 'run',
                               return_value=('ok', [_stale_terminal('t1', 'pane-warm')], None)):
            status, payload = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-warm', payload['groups'][0]['rows'][0]['name'])

        with mock.patch.object(self.chat_front, 'program', return_value=None):
            status, payload = terminals.list_json()
            result, snap = terminals.snapshot()
            html = terminals.body()
        self.assertEqual(503, status)
        self.assertEqual('bridge_missing', payload['error']['code'])
        self.assertEqual('missing', result[0])
        self.assertIsNone(snap)
        self.assertNotIn('pane-warm', json.dumps(payload))
        self.assertNotIn('pane-warm', html)

    def test_chat_list_runner_exception_returns_502_and_hides_exception_text(self):
        clock = FakeClock()
        logs = []
        marker = 'private-list-exception-marker'

        def failing_runner():
            raise RuntimeError(f'boom {marker}')

        terminals = self.chat_front.Terminals(
            logs.append, ttl=60, runner=failing_runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)

        status, payload = terminals.list_json()
        html = terminals.body()

        self.assertEqual(502, status)
        self.assertEqual('list_failed', payload['error']['code'])
        self.assertIn('chat: list: RuntimeError', logs)
        self.assertNotIn(marker, json.dumps(payload))
        self.assertNotIn(marker, html)
        self.assertFalse(any(marker in line for line in logs))

    def test_list_json_reports_freshness_and_refresh_failure_without_leaking_error(self):
        clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_iso = self.last_result.utc_iso(clock.wall)
        started, release = threading.Event(), threading.Event()
        marker = 'private-refresh-error-marker'
        phase = [0]

        def runner():
            phase[0] += 1
            if phase[0] == 1:
                return 'ok', [_stale_terminal('t1', 'pane-kept')], None
            if phase[0] == 2:
                started.set()
                release.wait(timeout=5)
                return 'err', self.chat_front.list_failure(f' ({marker})'), (502, 'no_core', f'down {marker}')
            return 'ok', [_stale_terminal('t2', 'pane-recovered')], None

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=20, runner=runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)
        self.addCleanup(release.set)

        status, first = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-kept', first['groups'][0]['rows'][0]['name'])
        self.assertEqual(original_iso, first['fetched_at'])
        self.assertIs(int, type(first['age_seconds']))
        self.assertEqual(0, first['age_seconds'])
        self.assertIs(False, first['refreshing'])
        self.assertIs(False, first['refresh_failed'])

        clock.advance(90)
        status, during = terminals.list_json()
        self.assertTrue(started.wait(timeout=60))
        self.assertEqual(200, status)
        self.assertEqual('pane-kept', during['groups'][0]['rows'][0]['name'])
        self.assertEqual(original_iso, during['fetched_at'])
        self.assertEqual(90, during['age_seconds'])
        self.assertIs(True, during['refreshing'])
        self.assertIs(False, during['refresh_failed'])

        release.set()
        self.assertTrue(terminals._cache.wait_idle(timeout=60))
        clock.advance(10)
        status, after_fail = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-kept', after_fail['groups'][0]['rows'][0]['name'])
        self.assertEqual(original_iso, after_fail['fetched_at'])
        self.assertEqual(100, after_fail['age_seconds'])
        self.assertIs(False, after_fail['refreshing'])
        self.assertIs(True, after_fail['refresh_failed'])
        encoded = json.dumps(after_fail)
        self.assertNotIn(marker, encoded)
        self.assertNotIn('no_core', encoded)
        self.assertNotIn('error', after_fail)

        clock.advance(15)
        terminals.list_json()
        self.assertTrue(terminals._cache.wait_idle(timeout=60))
        recovered_iso = self.last_result.utc_iso(clock.wall)
        status, after_recover = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-recovered', after_recover['groups'][0]['rows'][0]['name'])
        self.assertEqual(recovered_iso, after_recover['fetched_at'])
        self.assertEqual(0, after_recover['age_seconds'])
        self.assertIs(False, after_recover['refreshing'])
        self.assertIs(False, after_recover['refresh_failed'])


if __name__ == '__main__':
    unittest.main()

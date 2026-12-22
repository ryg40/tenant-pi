"""The contract of the servr routes: one table of cases (servr_contract_cases.json beside this file) says what each
route answers for each address kind and each sign-in. A case names the route, the method, the address kind
(loopback TCP, the public host on TCP, the serve host on the Unix socket), the sign-in (none, a session cookie, the
CLI token, the owner login of the serve host, the events token, the Authentik user name of the reverse proxy), and
the expected status, content type and the headers that clients read: the content policy, the cache rule, the cookie
flags and the redirect target. A WebSocket case also checks the Sec-WebSocket-Accept value and the first frame; the
events case checks the first message of the stream. A case of the Walkr or Memory pass checks that the answer keeps
the content type of the upstream, not a value of the fake.

The runner starts one server for the whole table in a scratch home on a scratch port. The server command is a
parameter: the environment variable SERVR_CONTRACT_SERVER holds a command line (shell quoting, `{port}` for the
port), and the default is the Python server of this checkout. The same table then runs against another server
program. The server gets the scratch home in HOME, the state folder as its working directory, and the config of the
scratch home: a public origin, the allowed Authentik user names, the serve host keys and an owner-rail upstream.
The command runs in the state folder with a short PATH (the fake tools, /usr/bin and /bin), so each path in it must
be absolute: the program and its script. A start failure shows the end of the server log. The Walkr pass goes to a
fake live Walkr server, the Memory pass to a fake viewer (a fake `node` on the PATH of the server), and the owner
rail to a fake producer: no request reaches a real Walkr, Memory or rail server. A case with `linux` runs only on
Linux where the TCP table can be read: the server reads the user of a client socket there.

A request has each header name once, unless a case sends a list. A header of the case replaces the field of the
same name that the address kind (Host, the headers of `tailscale serve`) or the WebSocket handshake sends by
default; a field of the sign-in replaces a field of the case.

A second test counts the rows of ROUTES of servr_server.py: each row needs a case for each address kind, so the
table also pins the route set of each kind. A missing row fails with its pattern, its handler and the kind. A case
that reaches no pass upstream must leave both upstreams untouched.

A case of a path below /api/v1/ also checks its answer against packages/servr/api/openapi.json (check_api): the
status, the media type and a JSON body, with the small checker schema_errors for the part of JSON Schema that the
file uses. Before the first case, schema_problems walks each schema of the file one time and fails a rule that the
checker does not read. The scratch home holds the made-up Travelr sample of the docs as its Travelr data."""
import argparse
import base64
import contextlib
import fcntl
import gzip
import hashlib
import http.client
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
from urllib.parse import quote, urlencode

from tests.test_servr import ROOT, SERVR, TOKEN_HEADER, Scratch, UnixConnection, request, serve_headers
from tests.servr_test_support import WS_GUID, Client, FakeRailProducer
from tests.test_servr_login import cookie_of, stored_key
from tests.test_servr_walkr import FakeWalkr, fake_open, fake_walkr, page_values, server_modules

TABLE = Path(__file__).with_name('servr_contract_cases.json')
PROGRAM = ROOT / 'packages/servr/server/servr_server.py'
API = ROOT / 'packages/servr/api/openapi.json'
API_PREFIX = '/api/v1/'
TRAVELR_SAMPLE = ROOT / 'packages/servr/docs/travelr-sample.json'
# The keywords that schema_errors reads. schema_problems fails a schema of openapi.json with another keyword: the
# checker passes no rule that it does not read. A list of types holds null for a value that can be null.
SCHEMA_WORDS = frozenset(('$ref', 'anyOf', 'type', 'enum', 'properties', 'required', 'additionalProperties', 'items',
                          'description'))
# The keywords that can stand beside $ref or anyOf: schema_errors reads only the $ref or the branches there.
BESIDE_WORDS = frozenset(('description',))
SCHEMA_PREFIX = '#/components/schemas/'
JSON_TYPES = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
              'string': lambda v: isinstance(v, str), 'boolean': lambda v: isinstance(v, bool),
              'integer': lambda v: isinstance(v, int) and not isinstance(v, bool),
              'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
              'null': lambda v: v is None}
SERVER_ENV = 'SERVR_CONTRACT_SERVER'
# The server must answer /healthz in this time after its start.
START_SECONDS = 30
ADDRESSES = ('loopback', 'public', 'serve')
SIGN_INS = ('none', 'session', 'fresh-session', 'token', 'owner', 'events-token', 'authentik')
# A case with `linux` needs Linux and this file: the server reads the user of a client socket from the TCP table.
TCP_TABLE = Path('/proc/net/tcp')
# The lines of the server log in a start failure.
LOG_LINES = 20
PLACEHOLDER = re.compile(r'\{([a-z_]+)\}')
# The fake memory viewer: `node --version` names Node 24; each other run is the child of the Memory pass. It reads
# the secret of its parent on its input, prints the ready line, writes each request with the result of the secret
# check and the Content-Type of its answer to $HOME/memory-got, and ends when its parent closes its input.
FAKE_MEMORY = '''#!{python}
import http.server, json, os, socketserver, sys, threading
if sys.argv[1:] == ['--version']:
    print('v24.0.0')
    sys.exit(0)
secret = sys.stdin.readline().strip()
got = os.path.join(os.environ['HOME'], 'memory-got')


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer.server_bind calls socket.getfqdn, a reverse lookup that can wait on the network (macOS) before
        # listening. No answer uses the name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Child(http.server.BaseHTTPRequestHandler):
    def answer(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        page = self.path == '/'
        kind = 'text/html; charset=utf-8' if page else 'application/json'
        with open(got, 'a') as file:
            file.write(json.dumps([self.command, self.path,
                                   self.headers.get('X-Tenant-Servr-Parent') == secret, kind]) + chr(10))
        body = b'<p>memory</p>' if page else b'{{}}'
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = answer

    def log_message(self, format, *args):
        pass


server = Server(('127.0.0.1', 0), Child)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({{'ready': True, 'port': server.server_address[1], 'mode': 'sample'}}), flush=True)
sys.stdin.read()
'''


def load_table():
    table = json.loads(TABLE.read_text(encoding='utf-8'))
    for extra in sorted(TABLE.parent.glob('servr_contract_cases_*.json')):
        table['cases'] = table['cases'] + json.loads(extra.read_text(encoding='utf-8')).get('cases', [])
    return table


def fill(text, values):
    """`text` with each {name} replaced by its value. An unknown name fails: a typo in the table is no silent
    case. A JSON body such as {} or {"a": 1} has no placeholder."""
    return PLACEHOLDER.sub(lambda match: str(values[match.group(1)]), text)


def server_command(port):
    """The command of the server under test: SERVR_CONTRACT_SERVER, else the Python server of this checkout."""
    template = os.environ.get(SERVER_ENV)
    if not template:
        return [sys.executable, '-B', str(PROGRAM), '--port', str(port)]
    return [part.replace('{port}', str(port)) for part in shlex.split(template)]


def cache_directives(headers):
    return {part.strip().lower() for part in headers['cache-control'].split(',')}


def directives(policy):
    """A Content-Security-Policy value as its directives: (name, sorted values) pairs in name order. The order of the
    directives and of their values, and the spaces, do not count. No value gives None."""
    if policy is None:
        return None
    parts = (part.split() for part in policy.split(';'))
    return sorted((words[0].lower(), sorted(words[1:])) for words in parts if words)


def tcp_table_readable():
    """True on Linux when the TCP table can be read: the condition of a case with `linux`."""
    return sys.platform.startswith('linux') and os.access(TCP_TABLE, os.R_OK)


def resolve(document, item):
    """`item`, or the part of `document` that its local $ref (#/components/...) names."""
    while '$ref' in item:
        node = document
        for part in item['$ref'].removeprefix('#/').split('/'):
            node = node[part]
        item = node
    return item


def schema_roots(node, where='#'):
    """(place, schema) of each named schema (a value of components/schemas) and of each `schema` value below
    `node` (of a content, a parameter, a header)."""
    if isinstance(node, dict):
        for key, value in node.items():
            place = f'{where}/{key}'
            if key == 'schema' or where + '/' == SCHEMA_PREFIX:
                yield place, value
            else:
                yield from schema_roots(value, place)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from schema_roots(value, f'{where}/{index}')


def schema_problems(document):
    """The places where a schema of the OpenAPI `document` holds a rule that schema_errors does not read: a keyword
    outside SCHEMA_WORDS, additionalProperties other than false, a keyword other than BESIDE_WORDS beside $ref or
    anyOf, or a $ref that names no schema of components/schemas. Each part of each schema counts: the properties,
    the items and the branches of anyOf, also where no answer has a value. [] when schema_errors reads each rule."""
    named = document.get('components', {}).get('schemas', {})
    problems, todo = [], list(schema_roots(document))
    while todo:
        where, schema = todo.pop()
        if not isinstance(schema, dict):
            problems.append(f'{where}: not a JSON object')
            continue
        unknown = sorted(set(schema) - SCHEMA_WORDS)
        if unknown:
            problems.append(f'{where}: the checker does not read {unknown}')
        if schema.get('additionalProperties', False) is not False:
            problems.append(f'{where}: additionalProperties other than false')
        for word in ('$ref', 'anyOf'):
            beside = sorted(set(schema) - BESIDE_WORDS - {word}) if word in schema else []
            if beside:
                problems.append(f'{where}: {beside} beside {word}')
        ref = schema.get('$ref')
        if ref is not None and not (isinstance(ref, str) and ref.startswith(SCHEMA_PREFIX)
                                    and ref.removeprefix(SCHEMA_PREFIX) in named):
            problems.append(f'{where}: the $ref {ref!r} names no schema of components/schemas')
        todo += [(f'{where}/properties/{key}', value) for key, value in schema.get('properties', {}).items()]
        todo += [(f'{where}/items', schema['items'])] if 'items' in schema else []
        todo += [(f'{where}/anyOf/{index}', branch) for index, branch in enumerate(schema.get('anyOf', ()))]
    return sorted(problems)


def schema_errors(document, schema, value, where='$'):
    """The places where `value` breaks `schema` of the OpenAPI `document`: the keywords of SCHEMA_WORDS, and
    additionalProperties only as false (an object then takes no other key). [] when it matches. The checker reads
    no other rule: the document must pass schema_problems first."""
    if '$ref' in schema:
        return schema_errors(document, resolve(document, schema), value, where)
    if 'anyOf' in schema:
        if any(not schema_errors(document, branch, value, where) for branch in schema['anyOf']):
            return []
        return [f'{where}: {value!r:.60} matches no branch of anyOf']
    types = schema.get('type', [])
    types = types if isinstance(types, list) else [types]
    if types and not any(JSON_TYPES[name](value) for name in types):
        return [f'{where}: {value!r:.60} is not {" or ".join(types)}']
    if 'enum' in schema and value not in schema['enum']:
        return [f'{where}: {value!r:.60} is not in {schema["enum"]}']
    errors = []
    if isinstance(value, dict):
        known = schema.get('properties', {})
        errors += [f'{where}.{key}: missing' for key in schema.get('required', ()) if key not in value]
        if 'additionalProperties' in schema:
            errors += [f'{where}.{key}: not in the schema' for key in value if key not in known]
        for key in sorted(value.keys() & known.keys()):
            errors += schema_errors(document, known[key], value[key], f'{where}.{key}')
    if isinstance(value, list) and 'items' in schema:
        for index, item in enumerate(value):
            errors += schema_errors(document, schema['items'], item, f'{where}[{index}]')
    return errors


def api_operation(document, method, path):
    """(path template, operation or None) of `path` in the OpenAPI `document`, with each {name} of a template as one
    path part; HEAD reads the GET operation. (None, None) for a path that the document does not name."""
    for template, item in document['paths'].items():
        pattern = '/'.join('[^/]+' if PLACEHOLDER.fullmatch(part) else re.escape(part) for part in template.split('/'))
        if re.fullmatch(pattern, path):
            return template, item.get('get' if method == 'HEAD' else method.lower())
    return None, None


def sample_values():
    """Values of the placeholders of a path for the route count, with no server."""
    secret, session = 'a' * 64, '20260101T000000Z-' + 'a' * 12
    return {name: 'a' * 32 for name in ('slug', 'archive_slug', 'archived_slug', 'deleted_slug',
                                        'public_archive_slug')} | {'walkr_secret': secret, 'walkr_session': session}


class ContractServer:
    """One server under test in a scratch home, with its fakes, sessions and the values of the placeholders."""

    def __init__(self, test):
        self.test = test
        self.scratch = scratch = Scratch(test)
        self.port = scratch.port
        public_host = '.'.join(('servr', 'example', 'org'))
        serve_host = '.'.join(('servr-pwa', 'tail0', 'ts', 'net'))
        scratch.servr_ok('setup', '--public-origin', 'https://' + public_host)
        # The Walkr pass: a fake live Walkr server with its record, and a walkr-compare that prints its page.
        self.walkr, _ = fake_walkr(test, scratch, start=False)
        # A JSON body over 1 KB so contract cases can verify gzip compression on the Walkr pass.
        self.walkr.body = json.dumps({'ok': True, 'pad': 'w' * 2048}).encode()
        self.walkr.etag = '"walkr-etag"'
        secret, session = page_values()
        fake_open(scratch, f'echo "http://127.0.0.1:{self.walkr.server_address[1]}/_walkr/compare/g/{secret}"\n')
        # The Memory pass: the fake viewer as the first node on the PATH of the server.
        tools = scratch.base / 'memory-bin'
        tools.mkdir()
        (tools / 'node').write_text(FAKE_MEMORY.format(python=sys.executable))
        (tools / 'node').chmod(0o755)
        scratch.env['PATH'] = f'{tools}:' + scratch.env['PATH']
        # The owner rail: a fake producer with no first message.
        self.rail = FakeRailProducer([])
        test.addCleanup(self.rail.close)
        config = scratch.home / '.config/tenant-servr/config.json'
        config.write_text(json.dumps({**json.loads(config.read_text()), 'tailnetServeHost': serve_host,
                                      'tailnetOwnerLogin': 'owner-login', 'publicAuthentikUsers': ['authentik-user'],
                                      'ownerRailUpstream': f'ws://127.0.0.1:{self.rail.port}/a2ui'}))
        # The verifier and the admin key in the file store of the scratch home (servr start makes them too).
        scratch.servr_ok('login', 'rotate')
        slugs = {name: scratch.upload(f'{name}.html', f'<h1>{name}</h1>\n')
                 for name in ('slug', 'archive_slug', 'archived_slug', 'deleted_slug', 'public_archive_slug')}
        for name in ('archived_slug', 'deleted_slug'):
            scratch.ok('archive', slugs[name])
        # The Travelr data of the reads below /api/v1/travelr/: the made-up sample of the docs.
        sample = json.loads(TRAVELR_SAMPLE.read_text(encoding='utf-8'))
        travelr = scratch.state.parent / 'travelr'
        travelr.mkdir(mode=0o700, parents=True, exist_ok=True)
        (travelr / 'page.json').write_text(json.dumps(sample), encoding='utf-8')
        self.values = {'port': self.port, 'local_origin': f'http://127.0.0.1:{self.port}',
                       'public_host': public_host, 'public_origin': 'https://' + public_host,
                       'serve_host': serve_host, 'serve_origin': 'https://' + serve_host,
                       'owner_login': 'owner-login', 'authentik_user': 'authentik-user',
                       'foreign_host': 'example' + '.invalid',
                       'walkr_secret': secret, 'walkr_session': session, 'walkr_etag': self.walkr.etag,
                       'admin_key': stored_key(scratch, None, 'file'), 'wrong_key': secrets.token_urlsafe(32),
                       'travelr_repo': quote(sample['repos'][0]['name'], safe=''),
                       'travelr_initiative': quote(sample['initiatives'][0]['id'], safe=''),
                       **slugs}
        self.start()
        state = scratch.state.parent
        self.cli_token = (state / 'cli-token').read_text().strip()
        self.events_token = (state / 'events-token').read_text().strip()
        self.sessions = {kind: self.log_in(kind) for kind in ('loopback', 'public')}
        # The cursor of the second page of sessions comes from an answer of the server under test: a client never
        # makes one. A failed read leaves a value that only the case of that page fails on.
        status, _, data = request(self.port, API_PREFIX + 'travelr/summary', token=False,
                                  headers={'Cookie': self.sessions['loopback']})
        self.values['travelr_cursor'] = (status == 200 and json.loads(data).get('sessionsNext')) or 'none'

    def start(self):
        """Start the server command in the state folder with the environment of the scratch home, as servr start
        does, and wait for its /healthz answer."""
        state = self.scratch.state.parent
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(state / 'server.log', 'w') as log:
            self.process = subprocess.Popen(server_command(self.port), cwd=state, env=self.scratch.env,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        self.test.addCleanup(self.stop)
        deadline = time.monotonic() + START_SECONDS
        while True:
            try:
                if request(self.port, '/healthz', token=False)[0] == 200:
                    return
            except OSError:
                pass
            if self.process.poll() is not None:
                self.test.fail(f'the server command ended (exit {self.process.returncode}) before a /healthz answer; '
                               f'the end of server.log:\n{self.log_tail()}')
            if time.monotonic() > deadline:
                self.test.fail(f'the server gave no /healthz answer in {START_SECONDS} s; '
                               f'the end of server.log:\n{self.log_tail()}')
            time.sleep(0.1)

    def log_tail(self):
        """The last lines of server.log: the scratch home goes away when the test ends."""
        path = self.scratch.state.parent / 'server.log'
        try:
            lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError as error:
            return f'(no log: {error})'
        return '\n'.join(lines[-LOG_LINES:]) or '(empty)'

    def stop(self):
        """End the process group of the server command: the server and its children."""
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()

    def log_in(self, kind):
        """The session cookie (name=value) of a new login on the origin of `kind`."""
        origin = self.values['public_origin'] if kind == 'public' else self.values['local_origin']
        body = urlencode({'user': 'admin', 'key': self.values['admin_key'], 'next': '/'}).encode()
        status, headers, data = request(self.port, '/login', host=self.host(kind), method='POST', body=body,
                                        token=False, headers={'Origin': origin,
                                                              'Content-Type': 'application/x-www-form-urlencoded'})
        self.test.assertEqual(303, status, f'the login on {kind}: {data[:200]!r}')
        return cookie_of(headers)

    def host(self, kind):
        return {'loopback': None, 'public': self.values['public_host'], 'serve': self.values['serve_host']}[kind]

    def sign_in(self, case):
        kind, how = case['address'], case['sign_in']
        session_kind = 'public' if kind == 'public' else 'loopback'
        return {'none': {}, 'session': {'Cookie': self.sessions[session_kind]},
                'fresh-session': {'Cookie': self.log_in(session_kind)} if how == 'fresh-session' else {},
                'token': {TOKEN_HEADER: self.cli_token},
                'owner': {'Tailscale-User-Login': self.values['owner_login']},
                'events-token': {'Authorization': 'Bearer ' + self.events_token},
                'authentik': {'X-Authentik-Username': self.values['authentik_user']}}[how]

    def fields(self, case):
        """The request header fields of `case` as (name, value) pairs, the sign-in last. A list value in `headers`
        gives one field for each item. A field of the sign-in replaces a field of the case with the same name."""
        sign_in = self.sign_in(case)
        own = {name.lower() for name in sign_in}
        pairs = [(name, fill(item, self.values)) for name, value in case.get('headers', {}).items()
                 if name.lower() not in own for item in (value if isinstance(value, list) else [value])]
        return pairs + list(sign_in.items())

    def send(self, case):
        """(status, headers, body, extra) of the request of `case`; extra is the first frame or the first event."""
        path, fields = fill(case['path'], self.values), self.fields(case)
        if case.get('websocket'):
            return self.handshake(case, path, fields)
        return self.exchange(case, path, fields)

    def exchange(self, case, path, fields):
        """send() for an HTTP request on the address kind of `case`: the fields of the address kind (Host, or the
        headers of `tailscale serve` on the Unix socket) that the case does not set, then the fields of the case.
        With `first_event`, a 200 answer is the event stream: its first message is the extra value. The request goes
        in one write: a server can answer a refusal after the head and close, and a second write of the body then
        fails with a broken pipe (http.client writes the head and the body apart)."""
        kind = case['address']
        body = fill(case['body'], self.values).encode() if 'body' in case else b''
        if kind == 'serve':
            connection, address = UnixConnection(self.scratch.socket), serve_headers(self.host(kind))
        else:
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
            address = {'Host': self.host(kind) or f'127.0.0.1:{self.port}'}
        own = {name.lower() for name, _ in fields}
        lines = [(name, value) for name, value in address.items() if name.lower() not in own] + fields
        if 'body' in case or case['method'] == 'POST':
            lines.append(('Content-Length', str(len(body))))
        head = ''.join(f'{name}: {value}\r\n' for name, value in lines)
        reply = None
        try:
            connection.connect()
            connection.sock.sendall(f"{case['method']} {path} HTTP/1.1\r\n{head}\r\n".encode('latin-1') + body)
            reply = connection.response_class(connection.sock, method=case['method'])
            reply.begin()
            headers = {name.lower(): value for name, value in reply.getheaders()}
            if reply.status != 200 or 'first_event' not in case['expect']:
                return reply.status, headers, reply.read(), None
            return reply.status, headers, b'', self.first_event(reply)
        finally:
            if reply is not None:
                reply.close()
            connection.close()

    def first_event(self, reply):
        """The first message (event, id, data) of an event stream, read as a browser reads it: a line ends with LF or
        CRLF; a line that starts with a colon is a comment; a field is `name:value` with one optional space after the
        colon; the data lines join with LF; a blank line ends a message, and a message with no data line is not
        given; the id stays from an earlier message; with no event field the event is `message`. reply.readline()
        also decodes a chunked stream. The end of the stream before a message fails the case."""
        event, last_id, data = '', None, []
        while True:
            raw = reply.readline()
            if not raw:
                self.test.fail(f'the event stream ended before its first message; read: event {event!r}, '
                               f'id {last_id!r}, data {data!r}')
            line = raw.removesuffix(b'\n').removesuffix(b'\r').decode('utf-8')
            if not line:
                if data:
                    return {'event': event or 'message', 'id': last_id, 'data': json.loads('\n'.join(data))}
                event = ''
                continue
            name, _, value = line.partition(':')
            value = value.removeprefix(' ')
            if name == 'event':
                event = value
            elif name == 'data':
                data.append(value)
            elif name == 'id' and '\0' not in value:
                last_id = value

    def handshake(self, case, path, fields):
        """send() for a WebSocket case. A 101 answer that the case expects also gives the Sec-WebSocket-Accept check
        and the first frame; another answer reads no frame."""
        client = Client(self.port, '', fields, host=self.host(case['address']), path=path,
                        unix=self.scratch.socket if case['address'] == 'serve' else None, method=case['method'])
        try:
            extra = None
            if client.status == 101 == case['expect']['status']:
                accept = base64.b64encode(hashlib.sha1((client.key + WS_GUID).encode()).digest()).decode()
                self.test.assertEqual(accept, client.headers.get('sec-websocket-accept'))
                frame = client.frame()
                self.test.assertIsNotNone(frame, 'no first frame')
                extra = json.loads(frame[1])
            return client.status, client.headers, b'', extra
        finally:
            client.close()

    def upstream_counts(self):
        path = self.scratch.home / 'memory-got'
        memory = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return len(self.walkr.got), memory


class ContractTests(unittest.TestCase):
    def test_each_classic_skip_link_has_a_unique_target(self):
        class Skip(HTMLParser):
            def __init__(self):
                super().__init__()
                self.links, self.targets = [], []

            def handle_starttag(self, tag, attrs):
                fields = dict(attrs)
                if tag == 'a' and 'skip-link' in fields.get('class', '').split():
                    self.links.append(fields.get('href'))
                if fields.get('id'):
                    self.targets.append('#' + fields['id'])

        server = ContractServer(self)
        paths = ['/', '/missing', '/login', '/logout', '/artifactr', '/artifactr/archive', '/v/{slug}',
                 '/configuratr', '/travelr']
        if server_modules()[0].phone_routes is not None:
            paths.extend(['/chat', '/chat/t/t1', '/chat/s/t1'])
        for path in paths:
            with self.subTest(path=path):
                status, _, body, _ = server.send({
                    'path': path, 'method': 'GET', 'address': 'public' if path == '/logout' else 'loopback',
                    'sign_in': 'none' if path == '/login' else 'session', 'expect': {}})
                self.assertEqual(404 if path == '/missing' else 200, status)
                markup = Skip()
                markup.feed(body.decode())
                self.assertTrue(markup.links)
                for href in markup.links:
                    self.assertEqual(1, markup.targets.count(href), href)

    def test_each_row_of_routes_has_a_case_for_each_address_kind(self):
        """The rows of ROUTES and the route sets of each address kind (PUBLIC_ROUTES, TAILNET_ROUTES): a row with
        no case for a kind fails with its pattern, its handler and the kind."""
        servr, _ = server_modules()
        values = sample_values()
        covered = set()
        for case in load_table()['cases']:
            path = PLACEHOLDER.sub(lambda match: values.get(match.group(1), 'x'), case['path']).split('?', 1)[0]
            row = next((pattern.pattern for pattern, _ in servr.ROUTES if pattern.fullmatch(path)), None)
            covered.add((row, case['address']))
        addresses = ADDRESSES if servr.phone_routes is not None else ('loopback', 'public')
        missing = [f'{pattern.pattern} ({handler.__name__}): {kind}' for pattern, handler in servr.ROUTES
                   for kind in addresses if (pattern.pattern, kind) not in covered]
        self.assertEqual([], missing, 'rows of ROUTES with no case for an address kind')

    def test_the_table_is_well_formed(self):
        table = load_table()
        ids = [case['id'] for case in table['cases']]
        self.assertEqual([], sorted({name for name in ids if ids.count(name) > 1}), 'case ids that are not unique')
        for case in table['cases']:
            with self.subTest(case=case['id']):
                self.assertIn(case['address'], ADDRESSES)
                self.assertIn(case['sign_in'], SIGN_INS)
                self.assertIn('status', case['expect'])
                policy = case['expect'].get('policy')
                self.assertTrue(policy is None or policy in table['policies'], policy)

    def test_each_case_of_the_table(self):
        table = load_table()
        document = json.loads(API.read_text(encoding='utf-8'))
        self.assertEqual([], schema_problems(document), 'rules of openapi.json that schema_errors does not read')
        server = ContractServer(self)
        for case in table['cases']:
            with self.subTest(case=case['id']):
                if case.get('linux') and not tcp_table_readable():
                    self.skipTest(f'not Linux, or {TCP_TABLE} cannot be read')
                walkr_before, memory_before = server.upstream_counts()
                status, headers, body, extra = server.send(case)
                walkr_after, memory_after = server.upstream_counts()
                decoded = (gzip.decompress(body)
                           if case['method'] != 'HEAD' and headers.get('content-encoding') == 'gzip' else body)
                self.check(table, server.values, case['expect'], status, headers, decoded, extra)
                path = fill(case['path'], server.values).split('?', 1)[0]
                if path.startswith(API_PREFIX):
                    self.check_api(document, case['method'], path, status, headers, decoded)
                upstream = case['expect'].get('upstream')
                passed = memory_after[len(memory_before):]
                self.assertEqual(1 if upstream == 'walkr' else 0, walkr_after - walkr_before, 'Walkr upstream')
                self.assertEqual(1 if upstream == 'memory' else 0, len(passed), 'Memory upstream')
                if upstream == 'walkr':
                    got = server.walkr.got[-1]
                    self.assertEqual((case['method'], fill(case['path'], server.values)),
                                     (got['method'], got['path']))
                    self.assertEqual(FakeWalkr.TYPE, headers.get('content-type'), 'the type of the upstream')
                if upstream == 'memory':
                    self.assertEqual([case['method'], fill(case['path'], server.values).removeprefix('/memory'),
                                      True], passed[0][:3])
                    self.assertEqual(passed[0][3], headers.get('content-type'), 'the type of the upstream')

    def check(self, table, values, expect, status, headers, body, extra):
        self.assertEqual(expect['status'], status, f'body: {body[:200]!r}')
        named = {'type': 'content-type', 'cache': 'cache-control', 'location': 'location'}
        for key, header in named.items():
            if key == 'cache' and isinstance(expect.get(key), list):
                self.assertLessEqual(set(expect[key]), cache_directives(headers))
            elif key in expect:
                self.assertEqual(fill(expect[key], values), headers.get(header), header)
        if 'policy' in expect:
            self.assertEqual(directives(fill(table['policies'][expect['policy']], values)),
                             directives(headers.get('content-security-policy')), 'Content-Security-Policy')
        for name, value in expect.get('headers', {}).items():
            expected = None if value is None else fill(value, values)
            self.assertEqual(expected, headers.get(name.lower()), name)
        if 'cookie' in expect:
            self.check_cookie(fill(expect['cookie']['name'], values), expect['cookie']['attributes'],
                              headers.get('set-cookie'))
        if 'json_keys' in expect:
            data = json.loads(body)
            self.assertEqual([], [key for key in expect['json_keys'] if key not in data], 'JSON keys')
        if 'first_frame' in expect:
            self.assertEqual(expect['first_frame'], {key: extra.get(key) for key in expect['first_frame']})
        if 'first_event' in expect:
            want = expect['first_event']
            self.assertEqual(want['event'], extra.get('event'))
            data = extra.get('data')
            self.assertEqual(want['data'], {key: data.get(key) for key in want['data']})
            self.assertEqual([], [key for key in want['data_keys'] if key not in data], 'event data keys')
            if {'epoch', 'seq'} <= set(want['data_keys']):
                self.assertEqual(f'{data["epoch"]}-{data["seq"]}', extra.get('id'))

    def check_api(self, document, method, path, status, headers, body):
        """An answer below /api/v1/ against openapi.json: a method with no operation answers 405; else the status is
        an answer of the operation, its media type is in the content of that answer, and a JSON body matches."""
        template, operation = api_operation(document, method, path)
        self.assertIsNotNone(template, f'openapi.json names no path for {path}')
        if operation is None:
            self.assertEqual(405, status, f'{method} {template} has no operation in openapi.json')
            return
        self.assertIn(str(status), operation['responses'], f'openapi.json names no answer {status}')
        content = resolve(document, operation['responses'][str(status)]).get('content', {})
        media = (headers.get('content-type') or '').split(';', 1)[0].strip()
        self.assertIn(media, content, f'openapi.json names no {media} answer {status}')
        if media == 'application/json' and method != 'HEAD':
            self.assertEqual([], schema_errors(document, content[media]['schema'], json.loads(body)),
                             f'the answer against openapi.json, {operation["operationId"]} {status}')

    def check_cookie(self, name, attributes, value):
        """The cookie name and its attributes. An expected attribute with a value must be exact; one with no value
        must be there with any value. No other attribute may be there."""
        self.assertIsNotNone(value, 'Set-Cookie')
        first, *parts = [part.strip() for part in value.split(';')]
        self.assertEqual(name, first.partition('=')[0])
        got = {part.partition('=')[0]: part for part in parts}
        for attribute in attributes:
            key = attribute.partition('=')[0]
            self.assertIn(key, got, attribute)
            if '=' in attribute:
                self.assertEqual(attribute, got[key])
        self.assertEqual(sorted(attribute.partition('=')[0] for attribute in attributes), sorted(got))


def write_scratch_app_build(app_root, folder_name, source_hash, inline_script, asset_body, asset_name='start.js',
                            extra_assets=None, route_preloads=None, head='<title>Servr</title>'):
    """Write a minimal valid app build folder with precompressed .br/.gz files and switch `current` atomically."""
    folder = app_root / folder_name
    immutable = folder / '_app/immutable/entry'
    immutable.mkdir(mode=0o700, parents=True, exist_ok=True)
    html = (f'<!doctype html><html><head>{head}'
            f'<link href="/_app/immutable/entry/{asset_name}" rel="modulepreload"></head>'
            f'<body><div class="app-root"></div><script>{inline_script}</script></body></html>\n').encode('utf-8')
    (folder / '200.html').write_bytes(html)
    (folder / '200.html.gz').write_bytes(gzip.compress(html, 9))
    asset = immutable / asset_name
    asset.write_bytes(asset_body)
    asset_gz = gzip.compress(asset_body, 9)
    (immutable / (asset_name + '.gz')).write_bytes(asset_gz)
    # Synthetic .br payload smaller than raw (used only to verify stored .br selection on Accept-Encoding: br).
    br_marker = b'BR-STORED-BYTES'
    (immutable / (asset_name + '.br')).write_bytes(br_marker)
    for rel, body in (extra_assets or {}).items():
        target = folder / rel.lstrip('/')
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(body)
    if route_preloads is not None:
        (folder / 'route-preloads.json').write_text(json.dumps(route_preloads), encoding='utf-8')
    (folder / 'build-meta.json').write_text(json.dumps({'sourceHash': source_hash, 'version': source_hash}),
                                            encoding='utf-8')
    tmp_link = app_root / f'.current-{secrets.token_hex(4)}'
    os.symlink(folder.name, tmp_link)
    os.replace(tmp_link, app_root / 'current')
    digest = base64.b64encode(hashlib.sha256(inline_script.encode('utf-8')).digest()).decode('ascii')
    return f"'sha256-{digest}'", br_marker, asset_gz


def start_with_app(test, app_pages, build_source_hash=None, extra_assets=None, route_preloads=None,
                   head='<title>Servr</title>'):
    """Start a ContractServer configured with `appPages` and an optional scratch app build."""
    server = ContractServer(test)
    # Reconfigure and restart with the requested appPages and build state.
    server.stop()
    config_path = server.scratch.home / '.config/tenant-servr/config.json'
    cfg = json.loads(config_path.read_text(encoding='utf-8'))
    if app_pages is None:
        cfg.pop('appPages', None)
    else:
        cfg['appPages'] = app_pages
    config_path.write_text(json.dumps(cfg), encoding='utf-8')
    app_root = server.scratch.home / '.local/share/tenant-servr/app'
    app_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = None
    if build_source_hash is not None:
        info = write_scratch_app_build(
            app_root, build_source_hash, build_source_hash,
            'window.__servr_boot = "build-one";',
            b'export const marker = "' + (b'x' * 2048) + b'";\n',
            extra_assets=extra_assets,
            route_preloads=route_preloads,
            head=head,
        )
    server.start()
    server.sessions = {kind: server.log_in(kind) for kind in ('loopback', 'public')}
    return server, app_root, info


class AppShellContractTests(unittest.TestCase):
    def _start_with_app(self, app_pages, build_source_hash=None, extra_assets=None, route_preloads=None,
                        head='<title>Servr</title>'):
        return start_with_app(self, app_pages, build_source_hash=build_source_hash, extra_assets=extra_assets,
                              route_preloads=route_preloads, head=head)

    def _source_hash(self):
        servr, _ = server_modules()
        return servr.app_build.source_hash()

    def test_app_shell_csp_hash_login_rules_precompression_and_live_reload(self):
        src_hash = self._source_hash()
        server, app_root, (expected_hash, br_marker, asset_gz) = self._start_with_app(['travelr'], src_hash)

        # 1. Fallback page on /travelr and deep link carries inline script SHA-256 hash, no unsafe-inline, no-cache.
        for path in ('/travelr', '/travelr/repos', '/travelr/initiatives/local-server'):
            for address in ('loopback', 'public'):
                status, headers, body, _ = server.send({
                    'path': path, 'method': 'GET', 'address': address, 'sign_in': 'session', 'expect': {'status': 200}
                })
                self.assertEqual(200, status, f'{address} {path}')
                self.assertEqual('no-cache', headers.get('cache-control'))
                csp = headers.get('content-security-policy') or ''
                self.assertIn(expected_hash, csp)
                self.assertNotIn('unsafe-inline', csp)
                self.assertIn(b'build-one', body)

        # 2. Login rules on loopback and public origins: no app answer without login on /travelr or deep link.
        for path in ('/travelr', '/travelr/repos'):
            for address in ('loopback', 'public'):
                status, headers, _, _ = server.send({
                    'path': path, 'method': 'GET', 'address': address, 'sign_in': 'none', 'expect': {'status': 303}
                })
                self.assertEqual(303, status, f'{address} {path} unauthenticated')
                self.assertEqual('/login?next=' + path, headers.get('location'))

        # 3. /_app/immutable/*: immutable cache, precompressed .br/.gz, open on loopback/public.
        for address in ('loopback', 'public'):
            status, headers, body, _ = server.send({
                'path': '/_app/immutable/entry/start.js', 'method': 'GET', 'address': address, 'sign_in': 'none',
                'headers': {'Accept-Encoding': 'gzip, br'}, 'expect': {'status': 200}
            })
            self.assertEqual(200, status)
            self.assertEqual('public, max-age=31536000, immutable', headers.get('cache-control'))
            self.assertEqual('br', headers.get('content-encoding'))
            vary_tokens = [token.strip().lower() for token in (headers.get('vary') or '').split(',') if token.strip()]
            self.assertIn('accept-encoding', vary_tokens)
            self.assertEqual(br_marker, body)

        status, headers, body, _ = server.send({
            'path': '/_app/immutable/entry/start.js', 'method': 'GET', 'address': 'loopback', 'sign_in': 'none',
            'headers': {'Accept-Encoding': 'gzip'}, 'expect': {'status': 200}
        })
        self.assertEqual(200, status)
        self.assertEqual('gzip', headers.get('content-encoding'))
        self.assertEqual(asset_gz, body)

        status, headers, body, _ = server.send({
            'path': '/_app/immutable/entry/start.js', 'method': 'GET', 'address': 'loopback', 'sign_in': 'none',
            'headers': {'Accept-Encoding': 'identity'}, 'expect': {'status': 200}
        })
        self.assertEqual(200, status)
        self.assertIsNone(headers.get('content-encoding'))
        self.assertIn(b'export const marker', body)

        # Path traversal and build metadata are refused.
        for blocked in ('/_app/../200.html', '/_app/build-meta.json'):
            status, _, _, _ = server.send({
                'path': blocked, 'method': 'GET', 'address': 'loopback', 'sign_in': 'session', 'expect': {'status': 404}
            })
            self.assertEqual(404, status, blocked)

        # 4. Atomic switch under a running server updates the fallback page and CSP hash with no restart,
        # while old immutable names remain available from the previous kept build.
        second_hash, _, _ = write_scratch_app_build(
            app_root, f'{src_hash}-00000002', src_hash,
            'window.__servr_boot = "build-two";',
            b'export const marker = "second";\n',
            asset_name='start-two.js',
        )
        self.assertNotEqual(expected_hash, second_hash)
        status, headers, body, _ = server.send({
            'path': '/travelr', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session', 'expect': {'status': 200}
        })
        self.assertEqual(200, status)
        self.assertIn(second_hash, headers.get('content-security-policy') or '')
        self.assertIn(b'build-two', body)
        status, _, old_body, _ = server.send({
            'path': '/_app/immutable/entry/start.js', 'method': 'GET', 'address': 'loopback', 'sign_in': 'none',
            'headers': {'Accept-Encoding': 'identity'}, 'expect': {'status': 200}
        })
        self.assertEqual(200, status)
        self.assertIn(b'export const marker', old_body)

    def test_route_preload_headers_preserve_csp_login_and_route_isolation(self):
        servr, _ = server_modules()
        src_hash = self._source_hash()
        extra_assets = {
            '_app/immutable/nodes/2.js': b'export const route = "summary";\n',
            '_app/immutable/nodes/5.js': b'export const route = "repo";\n',
            '_app/immutable/assets/travelr.css': b'.travelr {}\n',
        }
        route_preloads = {
            'version': 1,
            'routes': [
                {
                    'id': '/travelr',
                    'modules': ['/_app/immutable/nodes/2.js'],
                    'styles': ['/_app/immutable/assets/travelr.css'],
                    'reads': ['/api/v1/session', '/api/v1/travelr/summary'],
                },
                {
                    'id': '/travelr/repos/[name]',
                    'modules': ['/_app/immutable/nodes/5.js'],
                    'styles': ['/_app/immutable/assets/travelr.css'],
                    'reads': ['/api/v1/session', '/api/v1/travelr/repos/{name}'],
                },
            ],
        }
        server, _, (expected_hash, _, _) = self._start_with_app(
            ['travelr'], src_hash, extra_assets=extra_assets, route_preloads=route_preloads
        )

        # 1. Matched app routes carry their Link preloads (each entry a target with a set of attributes, in any order)
        # and keep a valid hash-based CSP (every inline script hashed).
        def link_entries(headers):
            entries = {}
            for part in (headers.get('link') or '').split(','):
                target, *attrs = [piece.strip() for piece in part.split(';')]
                self.assertTrue(target.startswith('<') and target.endswith('>'), part)
                self.assertNotIn(target[1:-1], entries, part)
                entries[target[1:-1]] = frozenset(attrs)
            return entries

        read = frozenset({'rel=preload', 'as=fetch', 'crossorigin=anonymous'})
        style = frozenset({'rel=preload', 'as=style', 'crossorigin=anonymous'})
        module = frozenset({'rel=modulepreload'})
        expected_by_path = {
            '/travelr': {
                '/api/v1/session': read, '/api/v1/travelr/summary': read,
                '/_app/immutable/assets/travelr.css': style, '/_app/immutable/nodes/2.js': module,
            },
            '/travelr/repos/alpha': {
                '/api/v1/session': read, '/api/v1/travelr/repos/alpha': read,
                '/_app/immutable/assets/travelr.css': style, '/_app/immutable/nodes/5.js': module,
            },
            # A parameter with Link delimiters or CR LF gives one encoded read entry and no extra entry.
            '/travelr/repos/a%3E%2C%3Cx%3E%3B%0D%0A': {
                '/api/v1/session': read, '/api/v1/travelr/repos/a%3E%2C%3Cx%3E%3B%0D%0A': read,
                '/_app/immutable/assets/travelr.css': style, '/_app/immutable/nodes/5.js': module,
            },
            # A dot-segment parameter gives no entry for that read.
            '/travelr/repos/%2e%2e': {
                '/api/v1/session': read,
                '/_app/immutable/assets/travelr.css': style, '/_app/immutable/nodes/5.js': module,
            },
        }
        for path, expected_links in expected_by_path.items():
            for address in ('loopback', 'public'):
                status, headers, body, _ = server.send({
                    'path': path, 'method': 'GET', 'address': address, 'sign_in': 'session', 'expect': {'status': 200}
                })
                self.assertEqual(200, status, f'{address} {path}')
                csp = headers.get('content-security-policy') or ''
                body_hashes = servr.app_build.inline_script_hashes(body)
                self.assertEqual([expected_hash], body_hashes)
                self.assertIn(expected_hash, csp)
                self.assertNotIn('unsafe-inline', csp)
                got_links = link_entries(headers)
                self.assertEqual(expected_links, got_links, f'{address} {path}')
        self.assertNotIn('/api/v1/travelr/summary', link_entries(server.send({
            'path': '/travelr/repos/alpha', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 200}
        })[1]))

        # 2. No sign-in on an app page is still 303 /login (with no Link preload), and a read without session is 401.
        for path in ('/travelr', '/travelr/repos/alpha'):
            for address in ('loopback', 'public'):
                status, headers, _, _ = server.send({
                    'path': path, 'method': 'GET', 'address': address, 'sign_in': 'none', 'expect': {'status': 303}
                })
                self.assertEqual(303, status, f'{address} {path}')
                self.assertEqual('/login?next=' + path, headers.get('location'))
                self.assertIsNone(headers.get('link'))
        for api_path in ('/api/v1/session', '/api/v1/travelr/summary', '/api/v1/travelr/repos/alpha'):
            for address in ('loopback', 'public'):
                status, _, _, _ = server.send({
                    'path': api_path, 'method': 'GET', 'address': address, 'sign_in': 'none', 'expect': {'status': 401}
                })
                self.assertEqual(401, status, f'{address} {api_path}')

        # 3. A path with no app route gets no preload of another page's read, and preload metadata is not served.
        for address in ('loopback', 'public'):
            status, headers, body, _ = server.send({
                'path': '/travelr/no-such-route', 'method': 'GET', 'address': address, 'sign_in': 'session',
                'expect': {'status': 200}
            })
            self.assertEqual(200, status, address)
            self.assertIsNone(headers.get('link'), address)
            self.assertIn(expected_hash, headers.get('content-security-policy') or '')
            self.assertEqual([expected_hash], servr.app_build.inline_script_hashes(body))

        status, _, _, _ = server.send({
            'path': '/_app/route-preloads.json', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 404}
        })
        self.assertEqual(404, status)

    def test_rollback_without_app_pages_or_without_matching_build_serves_classic(self):
        src_hash = self._source_hash()
        # Rollback 1: matching build exists, but `appPages` is absent -> classic page.
        server, _, _ = self._start_with_app(None, src_hash)
        status, headers, _, _ = server.send({
            'path': '/travelr', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session', 'expect': {'status': 200}
        })
        self.assertEqual(200, status)
        self.assertLessEqual({'private', 'no-cache'}, cache_directives(headers))
        self.assertNotIn('sha256-', headers.get('content-security-policy') or '')
        status, _, _, _ = server.send({
            'path': '/travelr/repos', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 404}
        })
        self.assertEqual(404, status)

        # Rollback 2: `appPages` names `travelr`, but build sourceHash does not match -> classic page.
        server2, _, _ = self._start_with_app(['travelr'], '0000000000000000')
        status, headers, _, _ = server2.send({
            'path': '/travelr', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session', 'expect': {'status': 200}
        })
        self.assertEqual(200, status)
        self.assertLessEqual({'private', 'no-cache'}, cache_directives(headers))
        self.assertNotIn('sha256-', headers.get('content-security-policy') or '')
        status, _, _, _ = server2.send({
            'path': '/travelr/repos', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 404}
        })
        self.assertEqual(404, status)

    def test_status_names_the_reason_of_each_classic_page(self):
        def forms(server):
            # The phone parts are not in each edition, and the bridge is not on each PATH.
            found = json.loads(server.scratch.servr_ok('--json', 'status').stdout)['page_forms']
            return {name: found[name].get('reason', found[name]['form']) for name in ('artifactr', 'travelr')}

        server, app_root, _ = self._start_with_app(None)
        config = server.scratch.home / '.config/tenant-servr/config.json'
        plain = json.loads(config.read_text())
        for pages, build, expected in ((None, None, 'no_app_pages'), (['travelr'], None, 'no_build'),
                                       (['travelr'], '0' * 16, 'build_mismatch'), ('travelr', None, 'app_pages_invalid'),
                                       (['travelr'], self._source_hash(), 'app')):
            with self.subTest(expected):
                server.stop()
                config.write_text(json.dumps({**plain, 'appPages': pages}))
                if build:
                    write_scratch_app_build(app_root, build, build, 'window.one = 1;', b'export const one = 1;')
                server.start()
                # The state file of `servr start`: the CLI sends its token only to the server that it names.
                (server.scratch.state.parent / 'server.json').write_text(json.dumps({'pid': server.process.pid}))
                other = expected if expected == 'app_pages_invalid' else 'no_app_pages'
                self.assertEqual({'artifactr': other, 'travelr': expected}, forms(server))
                text = server.scratch.servr_ok('status').stdout
                self.assertEqual(expected != 'app', any(line.startswith('classic page:') and 'travelr' in line
                                                        for line in text.splitlines()))
        # The key names a section after the start: the running server still serves the classic page.
        config.write_text(json.dumps({**plain, 'appPages': ['artifactr', 'travelr']}))
        self.assertEqual({'artifactr': 'restart', 'travelr': 'app'}, forms(server))
        server.stop()
        self.assertEqual({'artifactr': 'app', 'travelr': 'app'}, forms(server))

    def test_status_names_the_missing_bridge_only_with_the_phone_parts(self):
        server_modules()
        servr = types.ModuleType('servr_cli')
        servr.__file__ = str(SERVR)
        exec(compile(SERVR.read_text(encoding='utf-8'), str(SERVR), 'exec'), vars(servr))
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(
                os.environ, {'HOME': home, 'XDG_CONFIG_HOME': home, 'XDG_STATE_HOME': home, 'XDG_DATA_HOME': home,
                             'PATH': home}), mock.patch.object(servr, 'health', return_value=None):
            def status(as_json):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    servr.cmd_status(argparse.Namespace(json=as_json))
                return out.getvalue()
            if servr.chat_front is not None:
                self.assertEqual({'chat': servr.chat_front.PROGRAM}, json.loads(status(True))['missing_programs'])
                self.assertIn(servr.chat_front.PROGRAM, status(False))
            with mock.patch.object(servr, 'chat_front', None):
                self.assertNotIn('chat', (status(True) + status(False)).replace(home, '').lower())

    def test_artifactr_app_page_keeps_the_login_and_without_the_key_the_classic_page(self):
        src_hash = self._source_hash()
        server, _, (expected_hash, _, _) = self._start_with_app(['artifactr'], src_hash)
        for path in ('/artifactr', '/artifactr/archive'):
            status, headers, body, _ = server.send({
                'path': path, 'method': 'GET', 'address': 'public', 'sign_in': 'session', 'expect': {'status': 200}
            })
            self.assertEqual(200, status, path)
            self.assertIn(expected_hash, headers.get('content-security-policy') or '')
            self.assertIn(b'build-one', body)
            for address in ('loopback', 'public'):
                status, headers, _, _ = server.send({
                    'path': path, 'method': 'GET', 'address': address, 'sign_in': 'none', 'expect': {'status': 303}
                })
                self.assertEqual((303, '/login?next=' + path), (status, headers.get('location')), address)
        status, _, body, _ = server.send({
            'path': '/api/v1/session', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 200}
        })
        self.assertEqual((200, ['artifactr']), (status, json.loads(body)['appPages']))

        classic, _, _ = self._start_with_app(None, src_hash)
        for path in ('/artifactr', '/artifactr/archive'):
            status, headers, _, _ = classic.send({
                'path': path, 'method': 'GET', 'address': 'loopback', 'sign_in': 'session', 'expect': {'status': 200}
            })
            self.assertEqual(200, status, path)
            self.assertLessEqual({'private', 'no-cache'}, cache_directives(headers), path)
            self.assertNotIn('sha256-', headers.get('content-security-policy') or '')
        status, _, body, _ = classic.send({
            'path': '/api/v1/session', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 200}
        })
        self.assertEqual((200, []), (status, json.loads(body)['appPages']))

    def test_configuratr_app_page_keeps_the_login_and_without_the_key_the_classic_page(self):
        # Defect: the app page of Configuratr skips the login, or the rollback (no name in appPages) loses the classic
        # page with its edit form.
        src_hash = self._source_hash()
        server, _, (expected_hash, _, _) = self._start_with_app(['configuratr'], src_hash)
        for address in ('loopback', 'public'):
            status, headers, body, _ = server.send({
                'path': '/configuratr', 'method': 'GET', 'address': address, 'sign_in': 'session',
                'expect': {'status': 200}})
            self.assertEqual(200, status, address)
            self.assertIn(expected_hash, headers.get('content-security-policy') or '')
            self.assertIn(b'build-one', body)
            status, headers, _, _ = server.send({
                'path': '/configuratr', 'method': 'GET', 'address': address, 'sign_in': 'none',
                'expect': {'status': 303}})
            self.assertEqual((303, '/login?next=/configuratr'), (status, headers.get('location')), address)
        classic, _, _ = self._start_with_app(None, src_hash)
        status, headers, body, _ = classic.send({
            'path': '/configuratr', 'method': 'GET', 'address': 'loopback', 'sign_in': 'session',
            'expect': {'status': 200}})
        self.assertEqual(200, status)
        self.assertNotIn('sha256-', headers.get('content-security-policy') or '')
        self.assertIn(b'cfg-editing', body)
        self.assertIn(b'<dialog', body)

    def test_inline_script_hashes_take_each_end_tag_form_of_a_script(self):
        # Each end tag that ends a script in a browser: with attributes, with a TAB and a line feed, in mixed case, with "/".
        servr, _ = server_modules()
        page = '<script>a</script foo="bar"><p>b</p><SCRIPT>c</SCRIPT\t\n bar><script src="/s.js"></script/>'
        sha = lambda text: "'sha256-%s'" % base64.b64encode(hashlib.sha256(text.encode('utf-8')).digest()).decode('ascii')
        self.assertEqual([sha('a'), sha('c')], servr.app_build.inline_script_hashes(page.encode('utf-8')))

    def test_deps_ready_is_false_when_only_package_lock_changes(self):
        servr, _ = server_modules()
        app_build = servr.app_build
        tmp = Path(tempfile.mkdtemp(prefix='servr-deps-ready-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        for rel in app_build.REQUIRED_MODULES:
            path = tmp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('// stub\n', encoding='utf-8')
        pkg = {'name': 'servr-app', 'dependencies': {'effect': '4.2.1'}, 'devDependencies': {'vite': '8.4.1'}}
        lock = {
            'lockfileVersion': 3,
            'packages': {
                '': {'dependencies': pkg['dependencies'], 'devDependencies': pkg['devDependencies']},
                'node_modules/effect': {'version': '4.2.1', 'integrity': 'sha512-aaa'},
                'node_modules/vite': {'version': '8.4.1', 'integrity': 'sha512-bbb'},
                'node_modules/transitive-dep': {'version': '1.0.0', 'integrity': 'sha512-ccc'},
            },
        }
        (tmp / 'package.json').write_text(json.dumps(pkg), encoding='utf-8')
        (tmp / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
        (tmp / 'node_modules/.package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
        self.assertTrue(app_build.deps_ready(tmp))

        # Change only a transitive entry in package-lock.json; package.json and node_modules stay unchanged.
        lock['packages']['node_modules/transitive-dep']['version'] = '1.0.1'
        (tmp / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
        self.assertFalse(app_build.deps_ready(tmp))

    def test_invalid_build_with_missing_boot_file_does_not_become_current(self):
        servr, _ = server_modules()
        app_build = servr.app_build
        tmp = Path(tempfile.mkdtemp(prefix='servr-invalid-build-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        app_dir = tmp / 'app'
        app_root = tmp / 'data'
        app_dir.mkdir(mode=0o700)
        app_root.mkdir(mode=0o700)
        for rel in app_build.REQUIRED_MODULES:
            path = app_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('// stub\n', encoding='utf-8')
        pkg = {'name': 'servr-app', 'dependencies': {'effect': '4.2.1'}}
        lock = {
            'lockfileVersion': 3,
            'packages': {
                '': {'dependencies': pkg['dependencies']},
                'node_modules/effect': {'version': '4.2.1', 'integrity': 'sha512-aaa'},
            },
        }
        (app_dir / 'package.json').write_text(json.dumps(pkg), encoding='utf-8')
        (app_dir / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
        (app_dir / 'node_modules/.package-lock.json').write_text(json.dumps(lock), encoding='utf-8')

        prior_dir = app_root / '1111111111111111'
        write_scratch_app_build(app_root, prior_dir.name, '1111111111111111', 'window.__p=1;', b'export const a = 1;\n')
        # Fake Node 24 runner that emits a 200.html referencing a missing /_app/ boot file.
        fake_node = tmp / 'fake-node'
        fake_node.write_text(
            f'#!{sys.executable}\n'
            'import os, sys\n'
            'from pathlib import Path\n'
            'if sys.argv[1:] == ["--version"]:\n'
            '    print("v24.0.0")\n'
            '    raise SystemExit(0)\n'
            'if len(sys.argv) >= 3 and sys.argv[2] == "build":\n'
            '    out = Path(os.environ["SERVR_APP_OUT_DIR"])\n'
            '    (out / "_app/immutable/entry").mkdir(parents=True, exist_ok=True)\n'
            '    (out / "_app/immutable/entry/other.js").write_text("export const x = 1;\\n")\n'
            '    (out / "200.html").write_text(\n'
            '        "<!doctype html><html><head><link href=\\"/_app/immutable/entry/missing.js\\" rel=\\"modulepreload\\"></head>"\n'
            '        "<body><script>1</script></body></html>\\n"\n'
            '    )\n',
            encoding='utf-8',
        )
        fake_node.chmod(0o700)
        with mock.patch.dict(os.environ, {'SERVR_NODE': str(fake_node)}):
            with self.assertRaises(app_build.BuildError):
                app_build.build_app(app_dir=app_dir, data_dir=app_root, install='never')

        self.assertEqual(prior_dir.resolve(), (app_root / 'current').resolve())

    def test_source_read_failure_serves_classic_travelr_not_500(self):
        servr, _ = server_modules()
        app_build = servr.app_build
        tmp = Path(tempfile.mkdtemp(prefix='servr-src-fail-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        app_root = tmp / 'data'
        app_root.mkdir(mode=0o700)
        write_scratch_app_build(app_root, '1111111111111111', '1111111111111111', 'window.__p=1;', b'export const a = 1;\n')
        app_dir = tmp / 'app'
        app_dir.mkdir(mode=0o700)

        manager = app_build.AppManager(['travelr'], servr.PAGE_POLICY, app_dir=app_dir, data_dir=app_root, source_ttl=0)
        with mock.patch.object(app_build, 'source_hash', side_effect=OSError('simulated read failure')), \
             mock.patch.dict(os.environ, {'XDG_STATE_HOME': str(tmp / 'state')}):
            fake_handler = mock.Mock()
            fake_handler.server.app_manager = manager
            fake_handler.headers = {}
            match = next(pattern.fullmatch('/travelr') for pattern, fn in servr.ROUTES if fn is servr.travelr)
            answer = servr.travelr(fake_handler, match)
        self.assertEqual(200, answer.status)
        self.assertNotIn('sha256-', (answer.headers or {}).get('Content-Security-Policy', ''))
        self.assertNotIn(b'window.__p=1;', answer.body)

    def _make_stub_app_dir(self, app_build, app_dir):
        app_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        for rel in app_build.REQUIRED_MODULES:
            path = app_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('// stub\n', encoding='utf-8')
        pkg = {'name': 'servr-app', 'dependencies': {'effect': '4.2.1'}}
        lock = {
            'lockfileVersion': 3,
            'packages': {
                '': {'dependencies': pkg['dependencies']},
                'node_modules/effect': {'version': '4.2.1', 'integrity': 'sha512-aaa'},
            },
        }
        (app_dir / 'package.json').write_text(json.dumps(pkg), encoding='utf-8')
        (app_dir / 'package-lock.json').write_text(json.dumps(lock), encoding='utf-8')
        (app_dir / 'node_modules/.package-lock.json').write_text(json.dumps(lock), encoding='utf-8')

    def test_three_builds_keep_current_and_previous_prune_oldest_keep_backup(self):
        servr, _ = server_modules()
        app_build = servr.app_build
        tmp = Path(tempfile.mkdtemp(prefix='servr-three-builds-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        app_dir = tmp / 'app'
        app_root = tmp / 'data'
        app_root.mkdir(mode=0o700)
        self._make_stub_app_dir(app_build, app_dir)
        backup = app_root / 'backup'
        backup.mkdir(mode=0o700)
        (backup / 'keep.txt').write_text('keep\n', encoding='utf-8')
        staging_notes = app_root / '.staging-notes'
        staging_notes.write_text('notes\n', encoding='utf-8')
        staging_custom = app_root / '.staging-custom'
        staging_custom.mkdir(mode=0o700)
        (staging_custom / 'keep.txt').write_text('custom\n', encoding='utf-8')

        step_num = {'n': 0}

        def fake_step(cmd, cwd, env, label):
            if label != 'vite build':
                return
            step_num['n'] += 1
            n = step_num['n']
            out = Path(env['SERVR_APP_OUT_DIR'])
            (out / '_app/immutable/entry').mkdir(parents=True, exist_ok=True)
            (out / f'_app/immutable/entry/entry-{n}.js').write_text(f'export const build = {n};\n', encoding='utf-8')
            (out / '200.html').write_text(
                f'<!doctype html><html><head><link href="/_app/immutable/entry/entry-{n}.js" rel="modulepreload">'
                f'</head><body><script>window.__b={n};</script></body></html>\n',
                encoding='utf-8',
            )

        with mock.patch.object(app_build, 'find_node24', return_value=(Path('/usr/bin/true'), None)), \
             mock.patch.object(app_build, '_run_step', side_effect=fake_step):
            b1 = app_build.build_app(app_dir=app_dir, data_dir=app_root, install='never')
            b2 = app_build.build_app(app_dir=app_dir, data_dir=app_root, install='never')
            b3 = app_build.build_app(app_dir=app_dir, data_dir=app_root, install='never')

        self.assertEqual(Path(b3['dir']).resolve(), (app_root / 'current').resolve())
        self.assertEqual(Path(b2['dir']).resolve(), (app_root / 'previous').resolve())
        self.assertFalse(Path(b1['dir']).exists())
        self.assertEqual('keep\n', (backup / 'keep.txt').read_text(encoding='utf-8'))
        self.assertEqual('notes\n', staging_notes.read_text(encoding='utf-8'))
        self.assertEqual('custom\n', (staging_custom / 'keep.txt').read_text(encoding='utf-8'))

        fresh = app_build.AppManager(['travelr'], servr.PAGE_POLICY, app_dir=app_dir, data_dir=app_root)
        prev_asset = fresh.file_response('/_app/immutable/entry/entry-2.js', {})
        self.assertIsNotNone(prev_asset)
        self.assertEqual(b'export const build = 2;\n', prev_asset[0])

    def test_build_lock_held_refuses_second_build_without_changing_data_root(self):
        servr, _ = server_modules()
        app_build = servr.app_build
        tmp = Path(tempfile.mkdtemp(prefix='servr-build-lock-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        app_dir = tmp / 'app'
        app_root = tmp / 'data'
        app_root.mkdir(mode=0o700)
        self._make_stub_app_dir(app_build, app_dir)
        prior_name = '1111111111111111'
        write_scratch_app_build(app_root, prior_name, prior_name, 'window.__p=1;', b'export const a = 1;\n')

        lock_path = app_root / app_build.BUILD_LOCK
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            before_entries = sorted(p.name for p in app_root.iterdir())
            before_current = os.readlink(app_root / 'current')
            called_steps = []
            with mock.patch.object(app_build, 'find_node24', return_value=(Path('/usr/bin/true'), None)), \
                 mock.patch.object(app_build, 'deps_ready', return_value=True), \
                 mock.patch.object(app_build, '_run_step',
                                   side_effect=lambda _cmd, _cwd, _env, label: called_steps.append(label)):
                with self.assertRaises(app_build.BuildError) as ctx:
                    app_build.build_app(app_dir=app_dir, data_dir=app_root, install='never')
            self.assertEqual([], called_steps)
            self.assertEqual(3, ctx.exception.code)
            self.assertEqual(before_entries, sorted(p.name for p in app_root.iterdir()))
            self.assertEqual(before_current, os.readlink(app_root / 'current'))
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


if __name__ == '__main__':
    unittest.main()

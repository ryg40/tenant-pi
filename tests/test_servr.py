"""The servr module (the server servr and the store artifactr): a scan finding stores nothing; delete and
replace; the local server admits only loopback Host names, guards archive writes, sends the sandbox policy, escapes the facts, reads nothing outside
the store and gives out no field of the Walkr record (port, PID, agent token); the retention sweep; start twice, off, and a decoy PID; the remote
store over ssh."""
import base64
import datetime
import errno
import email.message
import fcntl
import gzip
import hashlib
from html.parser import HTMLParser
import http.client
import http.server
import json
import secrets
import os
import re
from pathlib import Path
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, unquote, urljoin, urlsplit
import zlib

from packages.servr.server.walkr_front import PROTOCOL

ROOT = Path(__file__).resolve().parents[1]
# The two CLIs: artifactr for the files of the store, servr for the server.
CLI = ROOT / 'packages/servr/skills/artifactr/scripts/artifactr'
SERVR = ROOT / 'packages/servr/skills/servr/scripts/servr'
# A plain marker in a file outside the store: no answer may hold it.
MARKER = 'outside-marker-7c1e'
# A fake ssh: it logs each call, then runs the remote command with sh -c in the remote home, as sshd does. A call
# from inside a remote command fails, so a forward loop ends at once.
FAKE_SSH = """#!/bin/sh
echo call >> "$FAKE_SSH_LOG"
if [ -n "$FAKE_SSH_INSIDE" ] || [ -n "$FAKE_SSH_EXIT" ]; then exit "${FAKE_SSH_EXIT:-255}"; fi
export FAKE_SSH_INSIDE=1
while [ $# -gt 0 ] && [ "$1" != "--" ]; do shift; done
cd "$FAKE_SSH_HOME" || exit 255
if [ -n "$FAKE_SSH_CUT" ]; then head -c "$FAKE_SSH_CUT" | HOME=$FAKE_SSH_HOME sh -c "$3"; exit 255; fi
HOME=$FAKE_SSH_HOME exec sh -c "$3"
"""


def free_port():
    with socket.socket() as probe:
        # Try random ports below the usual range for outgoing connections before we ask the system.
        for _ in range(100):
            port = 10000 + secrets.randbelow(32768 - 10000)
            try:
                probe.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


# The local CLI token of the scratch server on each port (Scratch.cli reads it after each start). The helpers send
# it, so a test of a protected route passes the login as the CLI does.
TOKENS = {}
TOKEN_HEADER = 'X-Tenant-Servr-Token'


def signed(port, headers):
    """`headers` with the local token of the server on `port`, when the test has one."""
    fields = dict(headers or {})
    if port in TOKENS:
        fields.setdefault(TOKEN_HEADER, TOKENS[port])
    return fields


class UnixConnection(http.client.HTTPConnection):
    """An HTTP connection to the Unix socket at `path` (the serve host of servr)."""

    def __init__(self, path):
        super().__init__('localhost', timeout=60)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def serve_headers(host):
    """The headers that `tailscale serve` sets for a Unix backend: Host localhost, and the host of the browser in
    X-Forwarded-Host."""
    forwarded = {'X-Forwarded-Host': host, 'X-Forwarded-Proto': 'https'} if host is not None else {}
    return {'Host': 'localhost', **forwarded}


def request(port, path, host=None, method='GET', headers=None, body=None, token=True, unix=None):
    """(status, headers, body) of one request (GET by default); `host` replaces the Host header. With `token`, the
    request carries the local token of the scratch server. With `unix`, the request goes to that Unix socket with the
    headers of `tailscale serve` for a Unix backend: Host localhost, and `host` in X-Forwarded-Host."""
    connection = UnixConnection(unix) if unix else http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    try:
        fields = signed(port, headers) if token else dict(headers or {})
        if unix:
            fields = {**fields, **serve_headers(host)}
        elif host is not None:
            fields['Host'] = host
        connection.request(method, path, body=body, headers=fields)
        reply = connection.getresponse()
        return reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()
    finally:
        connection.close()


def seed_config(home, port):
    """The config of a scratch home with its port, before its first `setup --port`. With no config, the old port of
    setup is the default 6790, and setup asks /healthz there: a test must not reach the server of the owner."""
    path = home / '.config/tenant-servr/config.json'
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps({'port': port}, indent=2) + '\n')
    path.chmod(0o600)


def png(width, height, rgb):
    """The bytes of a PNG file of one color."""
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))

    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    pixels = (b'\0' + rgb * width) * height
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b'')


def inline_image(data):
    return b'<img src="data:image/png;base64,' + base64.b64encode(data) + b'">'


def jpeg_facts(data):
    """(width, height, the RGB of the middle pixel, the RGB of the top left pixel) of JPEG bytes, decoded by Qt of
    the system Python apart from the store code."""
    script = ('import sys\nfrom PyQt6.QtGui import QImage\nq = QImage.fromData(sys.stdin.buffer.read(), b"JPEG")\n'
              'assert not q.isNull()\nc = lambda x, y: list(q.pixelColor(x, y).getRgb()[:3])\n'
              'print(q.width(), q.height(), *c(q.width() // 2, q.height() // 2), *c(0, 0))')
    done = subprocess.run(['/usr/bin/python3', '-I', '-B', '-c', script], input=data, capture_output=True,
                          env={'QT_QPA_PLATFORM': 'offscreen'}, check=True)
    values = [int(value) for value in done.stdout.split()]
    return values[0], values[1], tuple(values[2:5]), tuple(values[5:8])


def near(rgb, expected):
    return all(abs(a - b) <= 16 for a, b in zip(rgb, expected))


def renderer_missing():
    """The reason why this computer cannot run the isolated renderer, or None."""
    if not os.access('/usr/bin/bwrap', os.X_OK) or not os.access('/usr/bin/python3', os.X_OK):
        return 'the isolated renderer needs Bubblewrap and system Python'
    if subprocess.run(['/usr/bin/python3', '-I', '-B', '-c', 'import PyQt6.QtGui'], capture_output=True).returncode:
        return 'the isolated renderer needs PyQt6'
    return None


def sandbox_refused():
    """The reason why this computer does not permit the browser sandbox, or None. Chromium makes its own sandbox inside
    Bubblewrap, so a small Bubblewrap starts in another one. The name of the system says nothing: AppArmor, a sysctl or
    a container can refuse either one."""
    start = ['/usr/bin/bwrap', '--unshare-all', '--ro-bind', '/', '/', '--proc', '/proc', '--dev', '/dev', '--']
    if subprocess.run([*start, *start, '/usr/bin/true'], capture_output=True).returncode:
        return 'this computer does not permit the user namespaces of the browser sandbox'
    return None


def health_pid(port):
    try:
        status, _, body = request(port, '/healthz')
    except OSError:
        return None
    return json.loads(body).get('pid') if status == 200 else None


UNIX_SOCKET_MAX_BYTES = 99
SCRATCH_SOCKET_SUFFIX = '/home/.local/state/tenant-servr/serve.sock'


def scratch_tempdir():
    """A TemporaryDirectory whose resolved `serve.sock` path stays under 100 bytes whatever TMPDIR is."""
    prefix = 'sv-'
    # tempfile appends 8 random ASCII characters after `prefix`.
    max_base = UNIX_SOCKET_MAX_BYTES - len(f'/{prefix}' + ('x' * 8) + SCRATCH_SOCKET_SUFFIX)
    candidates = [tempfile.gettempdir()]
    for fallback in ('/tmp', '/var/tmp'):
        if fallback not in candidates:
            candidates.append(fallback)
    for candidate in candidates:
        try:
            resolved = str(Path(candidate).resolve())
        except OSError:
            continue
        if (len(os.fsencode(resolved)) <= max_base
                and os.path.isdir(resolved)
                and os.access(resolved, os.W_OK | os.X_OK)):
            return tempfile.TemporaryDirectory(prefix=prefix, dir=resolved)
    return tempfile.TemporaryDirectory(prefix=prefix)


class Scratch:
    """A scratch home with its own config, store and state, and a free port. The real home is never used."""

    def __init__(self, test, key_store='file'):
        temp = scratch_tempdir()
        test.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / 'home'
        self.home.mkdir()
        self.store = self.home / '.local/share/tenant-artifactr/store'
        self.state = self.home / '.local/state/tenant-servr/server.json'
        # The Unix socket of the serve host (kept under 100 bytes by scratch_tempdir; macOS limit is 104, Linux 108).
        self.socket = self.state.with_name('serve.sock')
        self.port = free_port()
        # A clean scan by default: the seam replaces the kit scanner, which needs the Betterleaks binary.
        # The admin key goes to the file store of the scratch home: no password system of the host is asked.
        # XDG_RUNTIME_DIR is the scratch folder, so no session cache of tenant-credsync is read.
        self.env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
                    'ARTIFACTR_SCAN_COMMAND': 'true', 'XDG_RUNTIME_DIR': str(self.base)}
        self.test = test
        test.addCleanup(self.kill_server)
        seed_config(self.home, self.port)
        self.servr_ok('setup', '--port', str(self.port), '--key-store', key_store)

    def cli(self, *args, **env):
        """Run the CLI artifactr: the files of the store."""
        return self.call(CLI, args, env)

    def servr(self, *args, **env):
        """Run the CLI servr: the server."""
        return self.call(SERVR, args, env)

    def call(self, program, args, env):
        done = subprocess.run([sys.executable, str(program), *args], env=self.env | env, text=True,
                              capture_output=True, timeout=60, cwd=self.base)
        if 'start' in args:
            self.remember_token()
        return done

    def remember_token(self):
        """Keep the local token of the server of this home for the request helpers."""
        token = self.home / '.local/state/tenant-servr/cli-token'
        if token.is_file():
            TOKENS[self.port] = token.read_text().strip()

    def ok(self, *args):
        done = self.cli(*args)
        self.test.assertEqual(0, done.returncode, done.stderr)
        return done

    def servr_ok(self, *args):
        done = self.servr(*args)
        self.test.assertEqual(0, done.returncode, done.stderr)
        return done

    def upload(self, name, content, *options):
        page = self.base / name
        page.write_text(content)
        out = self.ok('upload', str(page), *options).stdout
        line = next(line for line in out.splitlines() if line.startswith('slug:'))
        return line.split(':', 1)[1].strip()

    def files(self, slug):
        # Wait for an active publication. Ignore only pictures, not a forgotten scratch file.
        folder = os.open(self.store / slug, os.O_DIRECTORY)
        try:
            fcntl.flock(folder, fcntl.LOCK_SH)
            return {path.name: path.read_bytes() for path in (self.store / slug).iterdir()
                    if not re.fullmatch(r'(thumb|picture)-[0-9a-f]{24}\.jpg', path.name)}
        finally:
            os.close(folder)

    def kill_server(self):
        # Also on a failed test: the server of this scratch port stops.
        pid = health_pid(self.port)
        if pid:
            os.kill(pid, signal.SIGKILL)


class UploadTests(unittest.TestCase):
    def test_thumbnail_failure_preserves_each_upload_and_isolates_the_child(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib
        scratch = Scratch(self)
        for error in (FileNotFoundError(), subprocess.TimeoutExpired('render', 5),
                      subprocess.CalledProcessError(1, 'render')):
            with self.subTest(error=type(error)), mock.patch.dict(os.environ, {'COOKIE': MARKER, 'SESSION': MARKER}), \
                    mock.patch.object(store.subprocess, 'run', side_effect=error) as run:
                meta = store.add_artifact(scratch.store, b'first', 'test.md', 'text/markdown', 'test', None)
                slug = meta['slug']
                for source in (b'first', b'second'):
                    if source == b'second':
                        meta = store.replace_artifact(scratch.store, slug, source, 'test.md', 'text/markdown')
                    store.make_thumbnail(scratch.store, meta)
                    self.assertEqual(source, store.read_member(scratch.store, slug, store.SOURCE))
                    self.assertEqual(meta, store.read_meta(scratch.store, slug))
                    self.assertFalse(store.thumbnail_exists(scratch.store, meta))
                    self.assertEqual(source, run.call_args.kwargs['input'])
                for call in run.call_args_list:
                    self.assertTrue({'COOKIE', 'SESSION', 'HOME', 'XDG_CONFIG_HOME'}.isdisjoint(call.kwargs['env']))
                    self.assertNotIn(str(scratch.store), repr(call))
                    self.assertNotIn(MARKER, repr(call))

    def test_the_first_start_replaces_and_removes_each_picture_of_an_older_form(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib
        root = Scratch(self).store
        live, archived, failed = (store.add_artifact(root, f'<p>{n}</p>'.encode(), 'page.html', 'text/html', 'test', None)
                                  for n in range(3))

        def picture(meta):
            return root / meta['slug'] / store.thumbnail_name(store.thumbnail_key(meta))

        def first_form(meta):
            # A picture of the first form, as an older install has it: its key came from the version alone.
            key = hashlib.sha256(store.version(meta).encode()).hexdigest()[:24]
            path = root / meta['slug'] / f'thumb-{key}.jpg'
            path.write_bytes(b'old picture')
            return key, path

        old = {meta['slug']: first_form(meta) for meta in (live, archived, failed)}
        store.archive_artifact(root, archived['slug'])
        for _, path in old.values():
            self.assertTrue(path.is_file())
        # An old picture is never current: the page shows the type tile until the new picture is there.
        self.assertFalse(store.thumbnail_exists(root, live))
        self.assertIsNone(store.read_thumbnail(root, live['slug'], old[live['slug']][0]))

        def render(kind, source, page):
            if source == b'<p>2</p>':
                raise FileNotFoundError('no renderer')
            return b'new picture'

        stop = threading.Event()
        with mock.patch.object(store, 'render_thumbnail', side_effect=render):
            worker = threading.Thread(target=store.thumbnail_worker, args=(root, stop))
            worker.start()
            try:
                end = time.monotonic() + 10
                while not picture(live).is_file() and time.monotonic() < end:
                    time.sleep(0.05)
            finally:
                stop.set()
                worker.join(10)
        self.assertEqual(b'new picture', store.read_thumbnail(root, live['slug'], store.thumbnail_key(live)))
        # Also an archived artifact and a failed render keep no picture of the old form.
        for meta in (live, archived, failed):
            self.assertFalse(old[meta['slug']][1].exists(), meta['title'])
            self.assertEqual(meta is live, picture(meta).is_file(), meta['title'])
        # A replace removes each picture, also one of an older form.
        _, seeded = first_form(live)
        store.replace_artifact(root, live['slug'], b'<p>new</p>', 'page.html', 'text/html')
        self.assertFalse(seeded.exists())
        self.assertFalse(picture(live).exists())

    def test_a_picture_over_the_limit_is_not_stored(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib
        for size, kept in ((store.THUMBNAIL_LIMIT, True), (store.THUMBNAIL_LIMIT + 1, False)):
            done = subprocess.CompletedProcess([], 0, stdout=b'\xff\xd8' + bytes(size - 4) + b'\xff\xd9')
            with self.subTest(size=size), mock.patch.object(store.subprocess, 'run', return_value=done):
                self.assertEqual(kept, store.render_thumbnail('text/html', b'<p>page</p>') is not None)

    def test_thumbnail_renders_an_inline_screenshot(self):
        from tests.test_servr_walkr import server_modules
        if renderer_missing():
            self.skipTest(renderer_missing())
        source = inline_image(png(1200, 800, b'\x10\x80\xff'))
        store = server_modules()[0].store_lib
        picture = store.render_thumbnail('text/html', source)
        self.assertTrue(picture and picture.startswith(b'\xff\xd8') and picture.endswith(b'\xff\xd9'))
        # The picture has the form that its key names: the frame header (baseline or progressive) holds its size.
        frame = re.search(rb'\xff[\xc0\xc2]..\x08(..)(..)', picture, re.DOTALL)
        self.assertEqual(store.THUMBNAIL_FORM[:2], (int.from_bytes(frame[2]), int.from_bytes(frame[1])))

    def browser_store(self):
        """The store module with an empty configuration, a scratch store and the Chromium of this computer, and the part
        that this Chromium lacks here, or None. With None, it must draw a simple page. The free memory is read one time,
        so a later change of it changes no result."""
        store, root = self.given_store()
        reason = renderer_missing() or sandbox_refused()
        if reason:
            self.skipTest(reason)
        program, free = store.browser_of({}), store.browser_memory()[0]
        for name, value in (('load_config', {}), ('browser_of', program), ('browser_memory', (float('inf'),) * 2)):
            patch = mock.patch.object(store, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        if program is None:
            return store, root, 'no Chromium on this computer'
        if free < store.BROWSER_FREE:
            return store, root, 'too little free memory for the browser'
        shot = store.browser_shot(b'<body style="background:#0000ff">')
        self.assertIsNotNone(shot, 'each part is present, but the browser draws no simple page in the sandbox')
        middle = jpeg_facts(store.run_child('image', shot, check=True).stdout)[2]
        self.assertTrue(near(middle, (0, 0, 0xff)), middle)
        return store, root, None

    def test_the_script_of_a_page_reaches_no_network_and_no_host_file(self):
        store, _, reason = self.browser_store()
        if reason:
            self.skipTest(reason)
        hits = []

        class Probe(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(1)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Probe)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # One host file outside the home and one in the checkout. The same file below /static shows that the page can
        # load a file that the sandbox does hold.
        outside = Scratch(self).base / 'outside.js'
        outside.write_text('1;')
        inside = next((ROOT / 'packages/servr/server/web').glob('*.js'))
        blocked = [f'http://127.0.0.1:{server.server_port}/', outside.as_uri(), inside.as_uri()]

        def middle(addresses):
            page = """<body><script>
              const paint = (color) => { document.body.style.background = color; };
              const load = (src) => new Promise((done) => {
                const tag = document.createElement('script');
                tag.onload = () => done(true); tag.onerror = () => done(false);
                tag.src = src; document.head.append(tag);
              });
              Promise.all(%s.map(load)).then((all) => paint(all.includes(true) ? '#ff0000' : '#00ff00'));
            </script></body>""" % json.dumps(addresses)
            return jpeg_facts(store.render_thumbnail('text/html', b'<p>static</p>', page.encode()))[2]

        color = middle(blocked)
        self.assertTrue(near(color, (0, 0xff, 0)), color)
        self.assertEqual([], hits)
        color = middle([f'file:///static/{inside.name}'])
        self.assertTrue(near(color, (0xff, 0, 0)), color)

    def test_a_browser_that_hangs_or_fails_gives_the_fallback_and_the_worker_goes_on(self):
        store, root, reason = self.browser_store()
        broken = Scratch(self).base / 'broken'
        broken.mkdir()
        (broken / 'resources.pak').write_bytes(b'')
        (broken / 'chrome').write_bytes(Path('/usr/bin/false').read_bytes())
        (broken / 'chrome').chmod(0o755)
        # Each page has an inline picture of its own color for the fallback. The second page of a real browser paints
        # another color with its script: only a screenshot shows it.
        inline = [inline_image(png(300, 300, color)) for color in (b'\0\xc0\x40', b'\xc0\x40\0')]
        paint = b'<body><script>document.body.innerHTML = "";document.body.style.background = "#0000ff";</script>'
        cases = [('fails', broken / 'chrome', inline, [1, 1], (0xc0, 0x40, 0))]
        if not reason:
            pages = [inline[0] + b'<script>while (true);</script>', inline[1] + paint]
            cases.append(('hangs', store.browser_of({}), pages, [-9, 0], (0, 0, 0xff)))
        real, runs, seconds = subprocess.Popen, [], store.BROWSER_SECONDS

        def start(command, *args, **kwargs):
            child = real(command, *args, **kwargs)
            if 'browser' in command:
                # Only the first page can hang. The second one keeps the full time, also on a busy computer.
                store.BROWSER_SECONDS = seconds if runs else 3
                runs.append(child)
            return child

        for name, program, pages, codes, second in cases:
            runs.clear()
            with self.subTest(browser=name), mock.patch.object(store, 'browser_of', return_value=program), \
                    mock.patch.object(store.subprocess, 'Popen', side_effect=start), \
                    mock.patch.object(store, 'BROWSER_SECONDS', seconds):
                metas = [store.add_artifact(root, page, 'page.html', 'text/html', name, None) for page in pages]
                # The worker takes the newest change first: the failure comes before the good page.
                order = mock.patch.object(store, 'last_change', side_effect=lambda meta: meta['slug'] == metas[0]['slug'])
                stop = threading.Event()
                worker = threading.Thread(target=store.thumbnail_worker,
                                          args=(root, stop, lambda meta, source: source))
                with order:
                    worker.start()
                    try:
                        end = time.monotonic() + seconds + 20
                        while not all(store.thumbnail_exists(root, m) for m in metas) and time.monotonic() < end:
                            time.sleep(0.05)
                    finally:
                        stop.set()
                        worker.join(30)
                self.assertEqual(codes, [child.returncode for child in runs])
                for meta, color in zip(metas, ((0, 0xc0, 0x40), second)):
                    data = store.read_thumbnail(root, meta['slug'], store.thumbnail_key(meta))
                    self.assertIsNotNone(data)
                    middle = jpeg_facts(data)[2]
                    self.assertTrue(near(middle, color), middle)

    def test_only_a_timed_look_makes_the_wait_for_memory_longer(self):
        """The time between the timed looks grows up to its limit. Changes of the store add looks of their own, and they
        move no timed look."""
        def looks(changes):
            store, root = self.given_store()
            store.add_artifact(root, b'<p>page</p>', 'page.html', 'text/html', 'page', None)
            clock, found = [0], []

            class Stop:
                def is_set(self):
                    return clock[0] > 40 * store.BROWSER_WAIT

                def wait(self, seconds):
                    clock[0] += seconds
                    if clock[0] in changes:
                        os.utime(root, ns=(clock[0], clock[0]))

            def look(*args):
                found.append(clock[0])
                raise store.LittleMemory()

            with mock.patch.object(store, 'make_thumbnail', side_effect=look), \
                    mock.patch.object(store, 'time', mock.Mock(monotonic=lambda: clock[0])):
                store.thumbnail_worker(root, Stop())
            return found, store.BROWSER_WAIT_MAX

        quiet, limit = looks(())
        gaps = [after - before for before, after in zip(quiet, quiet[1:])]
        self.assertEqual(gaps, sorted(gaps))
        self.assertGreater(gaps[-1], gaps[0])
        self.assertLessEqual(gaps[-1], limit + 1)  # the worker looks at its clock once in a second
        changes = {gaps[0] // 3, gaps[0] // 2}  # before the first timed look
        self.assertEqual({*quiet, *changes}, set(looks(changes)[0]))

    def given_store(self):
        from tests.test_servr_walkr import server_modules
        return server_modules()[0].store_lib, Scratch(self).store

    def test_a_given_picture_is_the_picture_and_the_worker_does_not_draw_over_it(self):
        store, root = self.given_store()
        given = store.add_artifact(root, b'<p>one</p>', 'page.html', 'text/html', 'one', None, picture=b'given one')
        drawn = store.add_artifact(root, b'<p>two</p>', 'page.html', 'text/html', 'two', None)
        late = store.add_artifact(root, b'<p>three</p>', 'page.html', 'text/html', 'three', None)

        def render(kind, source, page):
            self.assertNotEqual(b'<p>one</p>', source, 'the worker drew a page with a given picture')
            # A picture given while the worker draws this page: the drawing must not replace it.
            if source == b'<p>three</p>':
                store.set_given_thumbnail(root, late['slug'], b'given three')
            return b'drawn'

        with mock.patch.object(store, 'render_thumbnail', side_effect=render):
            for meta in (given, drawn, late):
                store.make_thumbnail(root, meta)
            self.assertEqual(b'drawn', store.read_thumbnail(root, drawn['slug'], store.thumbnail_key(drawn)))
            # `artifactr thumb` on a page that has a drawn picture, then the next worker start and passes.
            store.set_given_thumbnail(root, drawn['slug'], b'given two')
            store.sweep_thumbnails(root)
            for meta in (given, drawn, late):
                store.make_thumbnail(root, store.read_meta(root, meta['slug']))
        for meta, picture in ((given, b'given one'), (drawn, b'given two'), (late, b'given three')):
            current = store.read_meta(root, meta['slug'])
            self.assertEqual(picture, store.read_thumbnail(root, meta['slug'], store.thumbnail_key(current)))
        # The drawn picture of the old key is gone, not only hidden.
        self.assertIsNone(store.read_member(root, drawn['slug'], store.thumbnail_name(store.thumbnail_key(drawn))))

    def test_a_new_version_without_a_given_picture_drops_the_old_one(self):
        store, root = self.given_store()
        old = store.add_artifact(root, b'<p>old</p>', 'page.html', 'text/html', 'page', None, picture=b'old')
        slug = old['slug']
        meta = store.replace_artifact(root, slug, b'<p>new</p>', 'page.html', 'text/html')
        self.assertIsNone(store.read_member(root, slug, store.picture_file(old)))
        self.assertIsNone(store.read_thumbnail(root, slug, store.thumbnail_key(meta)))
        with mock.patch.object(store, 'render_thumbnail', side_effect=lambda kind, source, page: b'drawn ' + source):
            store.make_thumbnail(root, meta)
        self.assertEqual(b'drawn <p>new</p>', store.read_thumbnail(root, slug, store.thumbnail_key(meta)))
        # A new version with a given picture gets that one.
        meta = store.replace_artifact(root, slug, b'<p>newer</p>', 'page.html', 'text/html', picture=b'newer')
        self.assertEqual(b'newer', store.read_thumbnail(root, slug, store.thumbnail_key(meta)))

    def test_a_failed_replace_or_thumb_never_loses_the_given_picture(self):
        store, root = self.given_store()
        real_replace, real_open, real_unlink = os.replace, os.open, os.unlink
        left = []
        for command, fail in (('replace', 'marker'), ('replace', 'picture'), ('replace', 'source'),
                              ('replace', 'meta.json'), ('thumb', 'picture'), ('thumb', 'meta.json'),
                              ('replace', 'old picture'), ('thumb', 'old picture'), ('replace', 'after source'),
                              ('replace', 'after meta.json'), ('thumb', 'after meta.json')):
            old = store.add_artifact(root, b'<p>one</p>', 'page.html', 'text/html', 'page', None, picture=b'old')
            slug, old_name = old['slug'], store.picture_file(old)

            def replace(src, dst, **kw):
                if dst == fail or (fail == 'picture' and dst.startswith('picture-')):
                    raise OSError(errno.EIO, 'test')
                real_replace(src, dst, **kw)
                if fail == f'after {dst}':
                    # An interruption after the real rename, before the code can note it.
                    raise KeyboardInterrupt

            def opened(path, *args, **kw):
                if fail == 'marker' and path == store.REPLACING:
                    raise OSError(errno.EIO, 'test')
                return real_open(path, *args, **kw)

            def unlink(path, **kw):
                if fail == 'old picture' and path == old_name:
                    raise OSError(errno.EIO, 'test')
                return real_unlink(path, **kw)

            with self.subTest(command=command, fail=fail), mock.patch.object(store.os, 'replace', replace), \
                    mock.patch.object(store.os, 'open', opened), mock.patch.object(store.os, 'unlink', unlink):
                call = ((lambda: store.set_given_thumbnail(root, slug, b'new')) if command == 'thumb' else
                        lambda: store.replace_artifact(root, slug, b'<p>two</p>', 'page.html', 'text/html',
                                                       picture=b'new'))
                if fail == 'old picture':
                    # After meta.json moved, a failed removal of the old picture is no failure of the write.
                    meta = call()
                    self.assertEqual(b'new', store.read_thumbnail(root, slug, store.thumbnail_key(meta)))
                    left.append((slug, old_name))
                    continue
                if fail.startswith('after '):
                    with self.assertRaises(KeyboardInterrupt):
                        call()
                    now = store.read_meta(root, slug)
                    store.sweep_thumbnails(root)
                    # The picture that the committed meta.json names stays.
                    self.assertEqual(b'new' if fail == 'after meta.json' else b'old',
                                     store.read_member(root, slug, store.picture_file(now)))
                    if command == 'replace':
                        # A source moved: the marker stays and refuses a conditional write.
                        self.assertTrue(store.replacement_interrupted(root, slug))
                        with self.assertRaises(store.ReplacementInterrupted):
                            store.set_archived(root, slug, True, store.write_target(now))
                    continue
                with self.assertRaises(OSError):
                    call()
                self.assertEqual(old, store.read_meta(root, slug))
                self.assertEqual(b'old', store.read_member(root, slug, old_name))
                if fail != 'meta.json' or command == 'thumb':
                    # No source moved: the old version is whole, and its picture is still sent.
                    self.assertEqual(b'old', store.read_thumbnail(root, slug, store.thumbnail_key(old)))
                    self.assertFalse(store.replacement_interrupted(root, slug))
        # The next start removes the old pictures that a failed removal left.
        store.sweep_thumbnails(root)
        for slug, name in left:
            self.assertIsNone(store.read_member(root, slug, name))

    def test_a_server_of_the_previous_version_keeps_a_given_picture(self):
        store, root = self.given_store()
        fresh = store.add_artifact(root, b'<p>one</p>', 'page.html', 'text/html', 'one', None, picture=b'given one')
        drawn = store.add_artifact(root, b'<p>two</p>', 'page.html', 'text/html', 'two', None)
        store.set_given_thumbnail(root, drawn['slug'], b'given two')
        # The sweep and the worker of the previous version remove each thumb-KEY.jpg but the one of their own key,
        # and that key never names a given picture.
        for meta in (fresh, drawn):
            for path in (root / meta['slug']).iterdir():
                if re.fullmatch(r'thumb-[0-9a-f]{24}\.jpg', path.name):
                    path.unlink()
        for meta, picture in ((fresh, b'given one'), (drawn, b'given two')):
            current = store.read_meta(root, meta['slug'])
            self.assertEqual(picture, store.read_thumbnail(root, meta['slug'], store.thumbnail_key(current)))

    def test_a_file_that_is_no_picture_or_over_the_limit_stores_nothing_and_changes_nothing(self):
        store, _ = self.given_store()
        scratch = Scratch(self)
        slug = scratch.upload('page.html', '<p>kept</p>\n')
        folder = scratch.store / slug
        meta = store.read_meta(scratch.store, slug)
        (folder / store.picture_file(meta)).write_bytes(b'drawn')
        before = scratch.files(slug), sorted(os.listdir(folder))
        page = scratch.base / 'new.html'
        page.write_text('<p>new</p>\n')
        # Over the limit: a PNG that decodes, with bytes after its end.
        pictures = {'text': b'not a picture', 'over the limit': png(64, 64, b'\0\0\xff') + bytes(10 * 1024 * 1024)}
        if not renderer_missing():
            pictures['broken PNG'] = b'\x89PNG\r\n\x1a\n' + bytes(64)
        for name, data in pictures.items():
            picture = scratch.base / 'picture.png'
            picture.write_bytes(data)
            for args in (('upload', str(page), '--thumb', str(picture)),
                         ('upload', str(page), '--replace', slug, '--thumb', str(picture)),
                         ('thumb', slug, str(picture))):
                with self.subTest(picture=name, command=args[0], replace='--replace' in args):
                    self.assertEqual(2, scratch.cli(*args).returncode)
                    self.assertEqual([slug], os.listdir(scratch.store))
                    self.assertEqual(before, (scratch.files(slug), sorted(os.listdir(folder))))
                    self.assertEqual(b'drawn', store.read_thumbnail(scratch.store, slug, store.thumbnail_key(meta)))

    def test_a_given_picture_comes_from_the_isolated_child(self):
        if renderer_missing():
            self.skipTest(renderer_missing())
        store, _ = self.given_store()
        scratch = Scratch(self)
        chart = scratch.base / 'chart.png'
        chart.write_bytes(png(900, 500, b'\x20\xa0\x40'))
        slug = scratch.upload('page.html', '<p>chart</p>\n', '--thumb', str(chart))
        meta = store.read_meta(scratch.store, slug)
        # The stored picture is a JPEG that the child made from the given picture.
        _, _, middle, _ = jpeg_facts(store.read_thumbnail(scratch.store, slug, store.thumbnail_key(meta)))
        self.assertTrue(near(middle, (0x20, 0xa0, 0x40)), middle)
        # `thumb` gives a stored page another picture.
        chart.write_bytes(png(500, 900, b'\xa0\x20\x40'))
        scratch.ok('thumb', slug, str(chart))
        meta = store.read_meta(scratch.store, slug)
        _, _, middle, _ = jpeg_facts(store.read_thumbnail(scratch.store, slug, store.thumbnail_key(meta)))
        self.assertTrue(near(middle, (0xa0, 0x20, 0x40)), middle)

    def test_the_picture_of_a_page_is_its_largest_inline_picture(self):
        from tests.test_servr_walkr import server_modules
        if renderer_missing():
            self.skipTest(renderer_missing())
        store = server_modules()[0].store_lib
        # The largest area is neither the first, the last, the widest nor the tallest. A larger image in a comment
        # is not on the page.
        thin, wide, large, tall = (png(40, 900, b'\xff\0\0'), png(700, 80, b'\0\0\xff'),
                                   png(300, 300, b'\0\xc0\x40'), png(150, 400, b'\xff\xff\0'))
        hidden = b'<!-- ' + inline_image(png(800, 800, b'\xff\0\xff')) + b' -->'
        page = (b'<h1>Results</h1><p>The run.</p>' + hidden
                + b''.join(inline_image(data) for data in (thin, wide, large, tall)))
        _, _, middle, _ = jpeg_facts(store.render_thumbnail('text/html', page))
        self.assertTrue(near(middle, (0, 0xc0, 0x40)), middle)

    def test_a_scan_finding_stops_the_upload_and_stores_nothing(self):
        scratch = Scratch(self)
        page = scratch.base / 'report.html'
        page.write_text('<h1>Report</h1>\n')
        done = scratch.cli('upload', str(page), ARTIFACTR_SCAN_COMMAND='false')
        self.assertEqual(5, done.returncode)
        self.assertEqual([], list(scratch.store.iterdir()) if scratch.store.exists() else [])

    def test_delete_removes_only_a_named_artifact_and_a_refusal_deletes_nothing(self):
        scratch = Scratch(self)
        gone, kept = (scratch.upload(f'page{n}.html', f'<p>{n}</p>\n') for n in range(2))
        # A link with a slug name to an artifact folder outside the store, whose meta.json names the link.
        outside = scratch.store.parent / ('o' * 32)
        outside.mkdir()
        (outside / 'meta.json').write_text(json.dumps({'slug': 'l' * 32, 'createdAt': '2026-01-01T00:00:00Z'}))
        (scratch.store / ('l' * 32)).symlink_to(outside)
        # A foreign folder with a slug name and no meta.json.
        (scratch.store / ('f' * 32)).mkdir()
        everything = sorted(path.name for path in scratch.store.iterdir())
        for bad in ('l' * 32, 'f' * 32, 'u' * 32):
            done = scratch.cli('delete', gone, bad)
            self.assertEqual(2, done.returncode, bad)
            self.assertEqual(everything, sorted(path.name for path in scratch.store.iterdir()), bad)
        scratch.ok('delete', gone)
        self.assertEqual(sorted(name for name in everything if name != gone),
                         sorted(path.name for path in scratch.store.iterdir()))
        self.assertTrue((outside / 'meta.json').is_file())
        self.assertTrue((scratch.store / kept / 'source').is_file())

    def test_with_no_title_option_the_title_comes_from_the_content_as_one_clean_line(self):
        scratch = Scratch(self)
        uploads = {
            'Weekly report second line': ('page.html', '<html><head><title> Weekly\u202e\x07 report\r\nsecond'
                                          '  line </title></head><body><h1>Other</h1></body></html>\n'),
            'Notes of the week': ('notes.md', '```\n# Not this\n```\n# Notes of the *week*\n\ntext\n'),
            'Given title': ('other.html', '<title>Content title</title>\n', '--title', 'Given title'),
            'bare': ('bare.md', 'No heading here.\n'),
        }
        for title, (name, content, *options) in uploads.items():
            slug = scratch.upload(name, content, *options)
            self.assertEqual(title, json.loads((scratch.store / slug / 'meta.json').read_text())['title'])

    def old_record(self, scratch, slug, **extra):
        """Make the record of `slug` the record of an upload before the title came from the content: no titleFrom,
        and the title is the stem of the file name."""
        path = scratch.store / slug / 'meta.json'
        meta = {key: value for key, value in json.loads(path.read_text()).items() if key != 'titleFrom'}
        path.write_text(json.dumps({**meta, 'title': Path(meta['fileName']).stem, **extra}, indent=2) + '\n')

    def test_retitle_writes_only_with_apply_and_only_a_file_name_title(self):
        scratch = Scratch(self)
        old = scratch.upload('weekly.html', '<title>Weekly report</title>\n<p>x</p>\n')
        self.old_record(scratch, old)
        # A title that the agent chose and that equals the stem of the file name.
        stem = scratch.upload('manual.html', '<title>Content title</title>\n', '--title', 'manual')
        before = {slug: scratch.files(slug) for slug in (old, stem)}
        scratch.ok('retitle')
        self.assertEqual(before, {slug: scratch.files(slug) for slug in (old, stem)})
        scratch.ok('retitle', '--apply')
        self.assertEqual(before[stem], scratch.files(stem))
        after = scratch.files(old)
        self.assertEqual(before[old]['source'], after['source'])
        self.assertEqual({**json.loads(before[old]['meta.json']), 'title': 'Weekly report', 'titleFrom': 'content'},
                         json.loads(after['meta.json']))

    def test_retitle_apply_with_the_key_remote_and_no_here_changes_nothing(self):
        scratch = Scratch(self)
        slug = scratch.upload('weekly.html', '<title>Weekly report</title>\n')
        self.old_record(scratch, slug)
        scratch.ok('setup', '--remote', 'computer-b')
        before = scratch.files(slug)
        self.assertNotEqual(0, scratch.cli('retitle', '--apply').returncode)
        self.assertEqual(before, scratch.files(slug))

    def test_retitle_apply_keeps_a_record_that_would_grow_over_the_read_limit(self):
        from tests.test_servr_walkr import server_modules
        scratch = Scratch(self)
        slug = scratch.upload('weekly.html', '<title>Weekly report</title>\n')
        self.old_record(scratch, slug, pad='')
        # The record is 8 bytes under the read limit of meta.json, and the new title is longer.
        size = (scratch.store / slug / 'meta.json').stat().st_size
        self.old_record(scratch, slug, pad='x' * (server_modules()[0].store_lib.META_LIMIT - 8 - size))
        before = scratch.files(slug)
        self.assertNotEqual(0, scratch.cli('retitle', '--apply').returncode)
        self.assertEqual(before, scratch.files(slug))
        self.assertIn(slug, [line.split('\t')[0] for line in scratch.ok('list').stdout.splitlines()])

    def test_json_list_has_the_keys_of_the_contract_in_the_order_of_the_text_form(self):
        scratch = Scratch(self)
        scratch.upload('first.html', '<p>1</p>\n', '--repo', 'demo-repo')
        archived = scratch.upload('second.md', '# Second\n', '--repo', '')
        scratch.ok('archive', archived)
        entries = json.loads(scratch.ok('--json', 'list').stdout)
        self.assertEqual([line.split('\t')[0] for line in scratch.ok('list').stdout.splitlines()],
                         [entry['slug'] for entry in entries])
        for entry in entries:
            self.assertEqual({'slug', 'title', 'expires', 'repo', 'created', 'fileName', 'archived'}, set(entry))
            meta = json.loads((scratch.store / entry['slug'] / 'meta.json').read_text())
            self.assertEqual((meta.get('repo'), meta['createdAt'], entry['slug'] == archived),
                             (entry['repo'], entry['created'], entry['archived']))
        self.assertEqual({'demo-repo', None}, {entry['repo'] for entry in entries})

    def test_content_title_returns_for_a_bad_declaration_and_unmatched_brackets(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib
        # The check: no exception. The HTML title depends on html.parser: None on 3.11.2, 'T' on 3.11.18 and 3.14.
        store.content_title(b'<![foo[bar]]><title>T</title>', 'text/html', 'page.html')
        store.content_title(b'# ' + b'[' * 16000, 'text/markdown', 'notes.md')


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Scratch(self)
        self.uploaded = {'page.html': '<h1>Page</h1>\n', 'notes.md': '# Notes\n\n| a | b |\n|---|---|\n| 1 | 2 |\n'}
        self.html = self.scratch.upload('page.html', self.uploaded['page.html'])
        self.markdown = self.scratch.upload('notes.md', self.uploaded['notes.md'])
        self.scratch.servr_ok('start')
        self.port = self.scratch.port

    def test_archive_refusals_leave_the_artifact_unchanged(self):
        origin = f'http://127.0.0.1:{self.port}'
        headers = {'Origin': origin, 'Content-Type': 'application/json'}
        before = self.scratch.files(self.html)
        cases = [({'Content-Type': 'application/json'}, b'{}', 403),
                 (headers | {'Origin': 'null'}, b'{}', 403),
                 (headers | {'Origin': f'http://127.0.0.1:{self.port - 1}'}, b'{}', 403),
                 (headers | {'Origin': f'http://localhost:{self.port}'}, b'{}', 403),
                 (headers | {'Sec-Fetch-Site': 'cross-site'}, b'{}', 403),
                 (headers | {'Content-Type': 'text/plain'}, b'{}', 415),
                 (headers | {'Content-Length': 'x'}, b'{}', 411), (headers, b' ' * 1025, 413),
                 (headers, b'[]', 400), (headers, b'{', 400)]
        path = '/api/archive/' + self.html
        for fields, body, expected in cases:
            with self.subTest(fields=fields, expected=expected):
                status, back, _ = request(self.port, path, method='POST', headers=fields, body=body)
                self.assertEqual(expected, status)
                self.assertNotIn('access-control-allow-origin', back)
                self.assertEqual(before, self.scratch.files(self.html))
        for method in ('GET', 'HEAD', 'OPTIONS'):
            status, back, _ = request(self.port, path, method=method, headers=headers)
            self.assertEqual((405, 'POST'), (status, back.get('allow')), method)
            self.assertEqual(before, self.scratch.files(self.html))
        for slug in ('short', 'u' * 32):
            status, _, body = request(self.port, '/api/archive/' + slug, method='POST', headers=headers, body=b'{}')
            self.assertEqual(404, status)
            self.assertIn('error', json.loads(body))

    def test_a_keep_alive_connection_answers_after_an_error_and_a_body_request_closes_it(self):
        # Each read waits at most 10 s: an answer with no end of body hangs, and the test fails.
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        first = None
        for path, expected in (('/no-such-route', 404), ('/healthz', 200)):
            connection.request('GET', path, headers=signed(self.port, {}))
            reply = connection.getresponse()
            reply.read()
            self.assertEqual(expected, reply.status, path)
            self.assertFalse(reply.will_close, path)
            first = first or connection.sock
            self.assertIs(first, connection.sock, path)
        # A body that the route does not read: the answer closes the connection.
        connection.request('POST', '/healthz', body=b'{}', headers=signed(self.port, {}))
        reply = connection.getresponse()
        reply.read()
        self.assertTrue(reply.will_close)
        # Two Content-Length headers (0, then 5): the answer closes the connection, so the body is never a request.
        fields = ''.join(f'{name}: {value}\r\n' for name, value in signed(self.port, {}).items())
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as raw:
            raw.sendall(('GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\n' + fields +
                         'Content-Length: 0\r\nContent-Length: 5\r\n\r\nGET /').encode())
            received = b''
            while chunk := raw.recv(4096):
                received += chunk
        self.assertIn(b'\r\nConnection: close\r\n', received)

    def test_another_local_user_cannot_archive_or_mark_seen(self):
        from tests.test_servr_walkr import server_modules
        server, _ = server_modules()
        path = '/api/archive/' + self.html
        handler = mock.Mock(path=path, command='POST', requestline=f'POST {path} HTTP/1.1',
                            client_address=('127.0.0.1', 1), headers=email.message.Message())
        handler.server.store = self.scratch.store
        for key, value in [('Host', 'localhost'), ('Origin', 'http://localhost'), ('Content-Length', '2'),
                           ('Content-Type', 'application/json')]:
            handler.headers[key] = value
        before = self.scratch.files(self.html)
        with mock.patch.object(server, 'peer_refusal', return_value='Another local user.'), \
                mock.patch.object(server, 'login_refusal', return_value=None):
            for action in ('archive', 'seen'):
                handler.path = f'/api/{action}/{self.html}'
                handler.requestline = f'POST {handler.path} HTTP/1.1'
                self.assertEqual(403, server.Handler.route(handler).status)
        self.assertEqual(before, self.scratch.files(self.html))
        handler.server.seen.mark.assert_not_called()
        handler.rfile.read.assert_not_called()

    def test_archive_and_restore_change_the_list_but_not_the_version_or_source(self):
        path = self.scratch.store / self.html / 'meta.json'
        before = json.loads(path.read_text()) | {'extra': 'keep'}
        path.write_text(json.dumps(before))
        path.chmod(0o640)
        headers = {'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin',
                   'Content-Type': 'application/json; charset=utf-8'}

        def state():
            return json.loads(request(self.port, '/api/state/' + self.html)[2])

        def write(action):
            status, _, data = request(self.port, f'/api/{action}/{self.html}', method='POST', headers=headers,
                                      body=b'{}')
            self.assertEqual(200, status)
            self.assertEqual({'slug': self.html, 'archived': action == 'archive'}, json.loads(data))

        live = state()
        write('archive')
        saved = state()
        self.assertNotEqual(live['state'], saved['state'])
        self.assertEqual(live['artifact'], saved['artifact'])
        meta = json.loads(path.read_text())
        datetime.datetime.strptime(meta.pop('archivedAt'), '%Y-%m-%dT%H:%M:%SZ')
        meta.pop('move', None)
        self.assertEqual(before, meta)
        self.assertEqual(0o640, path.stat().st_mode & 0o777)
        stamp = path.stat().st_ino
        write('archive')
        self.assertEqual(stamp, path.stat().st_ino)
        self.assertNotIn(self.html.encode(), request(self.port, '/artifactr')[2])
        status, _, archive = request(self.port, '/artifactr/archive')
        self.assertEqual(200, status)
        self.assertTrue(any(link == '/v/' + self.html for link in re.findall(r'href="([^"]+)"', archive.decode())))
        self.assertNotIn(b'<iframe', archive)
        addresses = re.findall(r'(?:href|src)="([^"]+)"', archive.decode())
        self.assertNotIn('/a/' + self.html, addresses)
        self.assertEqual(200, request(self.port, '/v/' + self.html)[0])
        for prefix in ('/a/', '/d/'):
            self.assertEqual(self.uploaded['page.html'].encode(), request(self.port, prefix + self.html)[2])
        write('restore')
        # A thumbnail can change the list hash between archive and restore.
        restored = state()
        self.assertNotEqual(saved['state'], restored['state'])
        self.assertEqual(live['artifact'], restored['artifact'])
        self.assertEqual(live['count'], restored['count'])
        self.assertIn(self.html.encode(), request(self.port, '/artifactr')[2])
        meta = json.loads(path.read_text())
        meta.pop('move', None)
        self.assertEqual(before, meta)

    def test_undo_and_delete_cannot_target_another_writers_archive(self):
        headers = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json'}

        def post(action, item):
            target = {key: item[key] for key in ('version', 'moveId')}
            status, _, body = request(self.port, f'/api/{action}/{self.html}', method='POST', headers=headers,
                                      body=json.dumps(target))
            return status, json.loads(body)

        def read(kind):
            items = json.loads(request(self.port, '/api/v1/artifactr/items?state=' + kind)[2])['items']
            return next(item for item in items if item['slug'] == self.html)

        original = read('live')
        status, receipt = post('archive', original)
        self.assertEqual(200, status)
        undo = {**original, 'moveId': receipt['moveId']}
        pending = read('archived')
        self.scratch.ok('restore', self.html)
        self.scratch.ok('archive', self.html)
        archived = self.scratch.files(self.html)
        for action, target in (('restore', undo), ('delete', pending)):
            self.assertEqual(409, post(action, target)[0])
            self.assertEqual(archived, self.scratch.files(self.html))

    def test_a_replacement_cannot_be_deleted_or_moved_by_an_old_selection(self):
        headers = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json'}
        self.scratch.ok('archive', self.html)
        old = json.loads(request(self.port, '/api/v1/artifactr/items?state=archived')[2])['items'][0]
        source = self.scratch.base / 'replacement.html'
        source.write_text('<h1>Replacement</h1>')
        self.scratch.ok('upload', '--replace', self.html, str(source))
        replaced = self.scratch.files(self.html)
        for action in ('delete', 'restore'):
            status, _, _ = request(self.port, f'/api/{action}/{self.html}', method='POST', headers=headers,
                                   body=json.dumps({'version': old['version'], 'moveId': old['moveId']}))
            self.assertEqual(409, status)
            self.assertEqual(replaced, self.scratch.files(self.html))

    def test_conditional_delete_keeps_an_interrupted_replacement_of_the_same_size(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib
        self.scratch.ok('archive', self.html)
        old = json.loads(request(self.port, '/api/v1/artifactr/items?state=archived')[2])['items'][0]
        target = {key: old[key] for key in ('version', 'moveId')}
        original = self.scratch.files(self.html)
        replacement = b'x' * len(original['source'])
        replace = os.replace

        def interrupt(src, dst, **kwargs):
            if dst == store.META:
                raise OSError('interrupted metadata rename')
            replace(src, dst, **kwargs)

        with mock.patch.object(store.os, 'replace', interrupt), self.assertRaises(OSError):
            store.replace_artifact(self.scratch.store, self.html, replacement, 'new.html', 'text/html')
        headers = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json'}
        # The refusal has its own code: a new check cannot clear the marker, only a new replace.
        def refused(action):
            status, _, body = request(self.port, f'/api/{action}/{self.html}', method='POST', headers=headers,
                                      body=json.dumps(target))
            self.assertEqual((409, 'REPLACE_INTERRUPTED'), (status, json.loads(body)['error']['code']), action)

        for action in ('delete', 'restore', 'archive'):
            refused(action)
        retained = self.scratch.files(self.html)
        self.assertEqual(replacement, retained['source'])
        self.assertEqual(original['meta.json'], retained['meta.json'])
        # A CLI command has no condition, so the marker does not stop it.
        # A seen write of the live item gets the refusal.
        self.scratch.ok('restore', self.html)
        refused('seen')

    def test_delete_removes_only_an_archived_artifact(self):
        headers = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json'}

        def delete(slug, fields=headers):
            return request(self.port, '/api/delete/' + slug, method='POST', headers=fields, body=b'{}')

        before = self.scratch.files(self.html)
        status, _, body = delete(self.html)
        self.assertEqual(409, status)
        self.assertIn('error', json.loads(body))
        self.assertEqual(before, self.scratch.files(self.html))
        for slug in (self.html, self.markdown):
            self.scratch.ok('archive', slug)
        archived = self.scratch.files(self.html)
        self.assertEqual(403, delete(self.html, headers | {'Origin': f'http://127.0.0.1:{self.port - 1}'})[0])
        self.assertEqual(archived, self.scratch.files(self.html))
        self.assertEqual(200, delete(self.html)[0])
        self.assertFalse((self.scratch.store / self.html).exists())
        self.assertNotIn(self.html, [line.split('\t')[0] for line in self.scratch.ok('list').stdout.splitlines()])
        page = request(self.port, '/artifactr/archive')[2].decode()
        self.assertEqual(['/v/' + self.markdown], re.findall(r'href="(/v/[^"]*)"', page))
        self.assertEqual(404, delete(self.html)[0])

    def test_the_server_admits_only_a_loopback_host_name(self):
        for host in ('rebind.invalid', f'rebind.invalid:{self.port}', '', '[::1', '127.0.0.1:99999'):
            for path in ('/healthz', '/'):
                self.assertEqual(403, request(self.port, path, host)[0], (host, path))
        for host in (f'127.0.0.1:{self.port}', 'localhost:1', '[::1]:8080', 'localhost'):
            self.assertEqual(200, request(self.port, '/healthz', host)[0], host)

    def test_thumbnail_needs_access_and_the_live_version_and_leaves_with_the_artifact(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib
        root, slug = self.scratch.store, self.html

        def picture():
            meta = store.read_meta(root, slug)
            key = store.thumbnail_key(meta)
            # The access rule holds also on hosts without the optional renderer.
            with mock.patch.object(store, 'render_thumbnail', return_value=b'picture'):
                store.make_thumbnail(root, meta)
            return f'/a/{slug}?thumb={key}', root / slug / store.thumbnail_name(key)

        url, old = picture()
        self.assertTrue(old.is_file())
        status, headers, _ = request(self.port, url)
        self.assertEqual(200, status)
        cached = {'If-None-Match': headers['etag']}
        self.assertEqual(401, request(self.port, url, headers=cached, token=False)[0])
        replace = os.replace

        def interrupt(src, dst, **kwargs):
            if dst == store.META:
                raise OSError('interrupted metadata rename')
            replace(src, dst, **kwargs)

        with mock.patch.object(store.os, 'replace', interrupt), self.assertRaises(OSError):
            store.replace_artifact(root, slug, b'partial', 'new.html', 'text/html')
        self.assertEqual(b'partial', store.read_member(root, slug, store.SOURCE))
        self.assertEqual(404, request(self.port, url, headers=cached)[0])
        picture()
        store.replace_artifact(root, slug, b'new', 'new.html', 'text/html')
        self.assertFalse(old.exists())
        current, path = picture()
        self.assertEqual(404, request(self.port, url, headers=cached)[0])
        self.assertEqual(200, request(self.port, current)[0])
        store.archive_artifact(root, slug)
        self.assertEqual(404, request(self.port, current)[0])
        store.delete_artifacts(root, [slug])
        self.assertFalse(path.exists())
        self.assertEqual(404, request(self.port, current)[0])

    def test_an_artifact_view_has_the_sandbox_policy_without_same_origin(self):
        # `?thumb` is the address of a preview frame of the index, with the theme of the page for a Markdown view:
        # it has the same policy.
        for path in ('/a/' + self.html, '/a/' + self.markdown, f'/a/{self.html}?thumb', f'/a/{self.markdown}?thumb',
                     f'/a/{self.markdown}?thumb&theme=torch-dark'):
            status, headers, _ = request(self.port, path)
            self.assertEqual(200, status, path)
            directives = {part.split()[0]: part.split()[1:]
                          for part in headers['content-security-policy'].split(';') if part.strip()}
            self.assertIn('sandbox', directives)
            self.assertNotIn('allow-same-origin', directives['sandbox'])
            # The frame parent is the admitted host by name: the web view of Sheprd refuses 'self' here.
            self.assertEqual([f'http://127.0.0.1:{self.port}'], directives['frame-ancestors'])

    def test_replace_keeps_the_slug_and_the_created_time_and_a_finding_changes_nothing(self):
        # An old created time, so a replace that writes the time of now shows.
        meta_file = self.scratch.store / self.html / 'meta.json'
        meta_file.write_text(json.dumps({**json.loads(meta_file.read_text()), 'createdAt': '2026-01-01T00:00:00Z'}))
        page = self.scratch.base / 'page2.html'
        page.write_text('<h1>Second</h1>\n')
        out = self.scratch.ok('upload', str(page), '--replace', self.html).stdout
        self.assertIn('slug: ' + self.html, out.splitlines())
        after = json.loads(meta_file.read_text())
        self.assertEqual('2026-01-01T00:00:00Z', after['createdAt'])
        self.assertIn('updatedAt', after)
        self.assertEqual(1, after['revision'])
        self.assertEqual(b'<h1>Second</h1>\n', request(self.port, '/a/' + self.html)[2])
        stored = self.scratch.files(self.html)
        page.write_text('<h1>Third</h1>\n')
        done = self.scratch.cli('upload', str(page), '--replace', self.html, ARTIFACTR_SCAN_COMMAND='false')
        self.assertEqual(5, done.returncode)
        self.assertEqual(stored, self.scratch.files(self.html))

    def test_the_index_cuts_only_after_filtering_and_sorting_the_whole_list(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib

        class Rows(HTMLParser):
            def handle_starttag(self, tag, attrs):
                slug = dict(attrs).get('data-slug')
                if slug:
                    rows.append(slug)

        expected = []
        for number in range(40):
            repo = 'another' if number % 4 == 0 else 'my repo'
            title = f'Plan {number:02}' if number >= 10 else 'Other'
            meta = store.add_artifact(self.scratch.store, b'text', 'report.md', 'text/markdown', title, repo)
            if repo == 'my repo' and number >= 10:
                expected.append(meta['slug'])
        for view, limit in (('table', 15), ('gallery', 12)):
            for start in range(0, len(expected), limit):
                page = 1 + start // limit
                query = (f'?page={page}&view={view}&sort=name&dir=asc&repo=my+repo'
                         '&filter=plan+repo%3A%22my+repo%22')
                data = json.loads(request(self.port, '/api/v1/artifactr/items' + query)[2])
                self.assertEqual(len(expected), data['total'])
                self.assertEqual(page, data['page'])
                slugs = [item['slug'] for item in data['items']]
                self.assertEqual(expected[start:start + limit], slugs)
                rows = []
                Rows().feed(request(self.port, '/artifactr' + query)[2].decode())
                self.assertEqual(slugs, rows)

    def test_the_index_sorts_an_edited_artifact_by_its_updated_time(self):
        # The edited artifact is the oldest by its created time and the newest by its last change.
        times = {self.html: {'createdAt': '2026-01-01T00:00:00Z', 'updatedAt': '2026-03-01T00:00:00Z'},
                 self.markdown: {'createdAt': '2026-02-01T00:00:00Z'}}
        for slug, stamps in times.items():
            meta_file = self.scratch.store / slug / 'meta.json'
            meta = {key: value for key, value in json.loads(meta_file.read_text()).items() if key != 'updatedAt'}
            meta_file.write_text(json.dumps(meta | stamps))
        body = request(self.port, '/artifactr')[2].decode()
        rows = dict(re.findall(r'<tr data-key="[^"]*" data-slug="([^"]+)".*?<td data-sort="([^"]*)"><time', body))
        self.assertEqual({self.html: '2026-03-01T00:00:00Z', self.markdown: '2026-02-01T00:00:00Z'}, rows)
        self.assertEqual([self.html, self.markdown], list(rows))

    def test_the_index_and_the_viewer_escape_the_facts(self):
        # Built from parts: the markup is never one literal of this file. One mark each for the title, the file
        # name and the repo.
        marks = ('t4k', 'f4k', 'r4k')
        markup = {mark: '<' + f'b data-mark="{mark}">' for mark in marks}
        slug = self.scratch.upload(markup['f4k'] + '.html', '<p>x</p>\n', '--title', markup['t4k'],
                                   '--repo', markup['r4k'])
        for path in ('/artifactr', '/v/' + slug):
            status, _, body = request(self.port, path)
            self.assertEqual(200, status, path)
            for mark in marks:
                self.assertNotIn(markup[mark].encode(), body, (path, mark))
                self.assertIn(('&lt;' + f'b data-mark=&quot;{mark}&quot;&gt;').encode(), body, (path, mark))

    def test_artifact_lists_keep_the_band_links_theme_picker_and_row_actions(self):
        from tests.test_servr_walkr import server_modules

        class Controls(HTMLParser):
            def __init__(self, slug):
                super().__init__()
                self.slug = slug
                self.header = self.row = self.picker = self.has_theme = False
                self.band_links, self.row_links, self.actions = set(), set(), set()
                self.button = None

            def handle_starttag(self, tag, attrs):
                fields = dict(attrs)
                if tag == 'header':
                    self.header = True
                elif tag == 'tr':
                    self.row = fields.get('data-slug') == self.slug
                elif self.header and tag == 'a':
                    self.band_links.add(fields.get('href'))
                elif self.header and tag == 'select':
                    self.picker = 'data-theme-picker' in fields
                elif self.picker and tag == 'option':
                    self.has_theme = True
                elif self.row and tag == 'a' and fields.get('aria-hidden') != 'true':
                    self.row_links.add(fields.get('href'))
                elif self.row and tag == 'button':
                    self.action = fields.get('data-action')
                    self.button = ''

            def handle_data(self, data):
                if self.button is not None:
                    self.button += data

            def handle_endtag(self, tag):
                self.header = self.header and tag != 'header'
                self.picker = self.picker and tag != 'select'
                self.row = self.row and tag != 'tr'
                if self.row and tag == 'button':
                    self.actions.add(self.action or self.button.strip())
                    self.button = None

        self.scratch.ok('archive', self.markdown, self.html)
        slug = self.scratch.upload('trail.html', '<p>Trail</p>', '--repo', 'field-notes')
        band = {'/', '/logout'} | set(re.findall(r'href="([^"]+)"', server_modules()[0].section_links()))
        for path, sample, actions in (('/artifactr', slug, {'field-notes', 'Archive'}),
                                      ('/artifactr/archive', self.markdown, {'restore', 'delete'})):
            controls = Controls(sample)
            controls.feed(request(self.port, path)[2].decode())
            self.assertEqual(band | ({'/artifactr/archive'} if path == '/artifactr' else set()), controls.band_links)
            self.assertTrue(controls.has_theme)
            self.assertIn('/v/' + sample, controls.row_links)
            if path == '/artifactr':
                self.assertIn('/d/' + sample, controls.row_links)
            self.assertLessEqual(actions, controls.actions)

    def test_artifact_list_pagers_bracket_multi_page_lists_and_vanish_on_one_page(self):
        from tests.test_servr_walkr import server_modules
        store = server_modules()[0].store_lib

        class Pagers(HTMLParser):
            def __init__(self, path):
                super().__init__()
                self.path = path
                self.in_main = self.in_nav = self.seen_table = self.after_table = False
                self.before = self.after = None
                self.live_before = self.live_after = False
                self._links = None
                self._live = False

            def handle_starttag(self, tag, attrs):
                fields = dict(attrs)
                if tag == 'main':
                    self.in_main = True
                elif self.in_main and tag == 'table':
                    self.seen_table = True
                elif self.in_main and tag == 'nav':
                    self.in_nav = True
                    self._links = set()
                    self._live = False
                elif self.in_nav and tag == 'a':
                    # The destination of the link from the requested page: its path and its query.
                    target = urlsplit(urljoin(self.path, fields.get('href', '')))
                    query = parse_qs(target.query, keep_blank_values=True)
                    self._links.add((target.path, tuple(sorted((k, tuple(v)) for k, v in query.items()))))
                if self.in_nav and fields.get('aria-live'):
                    self._live = True

            def handle_endtag(self, tag):
                if tag == 'main':
                    self.in_main = False
                elif self.in_main and tag == 'table':
                    self.after_table = True
                elif self.in_nav and tag == 'nav':
                    if not self.seen_table:
                        self.before, self.live_before = self._links, self._live
                    elif self.after_table:
                        self.after, self.live_after = self._links, self._live
                    self.in_nav = False

        def parse(path):
            parsed = Pagers(path)
            parsed.feed(request(self.port, path)[2].decode())
            return parsed

        def link(path, **params):
            return path, tuple(sorted((k, (str(v),)) for k, v in params.items()))

        # An archive with one page has neither a top nor a bottom pager.
        self.scratch.ok('archive', self.markdown)
        one = parse('/artifactr/archive')
        self.assertIsNone(one.before)
        self.assertIsNone(one.after)

        # Multi-page index (table and gallery) and multi-page archive: both pagers share targets, one live region.
        for number in range(32):
            repo = 'other' if number == 0 else 'my repo'
            store.add_artifact(self.scratch.store, b'<p>x</p>', f'item-{number}.html', 'text/html',
                               f'Item {number:02}', repo)
        for number in range(16):
            meta = store.add_artifact(self.scratch.store, b'<p>a</p>', f'arch-{number}.html', 'text/html',
                                      f'Arch {number:02}', 'my repo')
            store.archive_artifact(self.scratch.store, meta['slug'])

        cases = (
            ('/artifactr?page=1', {link('/artifactr', page=2)}),
            ('/artifactr?page=2&view=gallery&repo=my+repo',
             {link('/artifactr', page=1, view='gallery', repo='my repo'),
              link('/artifactr', page=3, view='gallery', repo='my repo')}),
            ('/artifactr/archive?page=1', {link('/artifactr/archive', page=2)}),
            ('/artifactr/archive?page=2', {link('/artifactr/archive', page=1)}),
        )
        for path, expected in cases:
            got = parse(path)
            self.assertEqual(expected, got.before, path)
            self.assertEqual(expected, got.after, path)
            self.assertNotEqual(got.live_before, got.live_after, path)

        # An index filtered down to one page has neither pager.
        filtered = parse('/artifactr?repo=other')
        self.assertIsNone(filtered.before)
        self.assertIsNone(filtered.after)

    def test_html_viewer_header_keeps_the_links_theme_picker_and_facts(self):
        class Header(HTMLParser):
            def __init__(self):
                super().__init__()
                self.inside = self.in_picker = self.has_theme = False
                self.text = ''
                self.links = {}

            def handle_starttag(self, tag, attrs):
                if tag == 'header':
                    self.inside = True
                elif self.inside and tag == 'a':
                    self.href = dict(attrs).get('href')
                    self.link_start = len(self.text)
                elif self.inside and tag == 'select':
                    self.in_picker = 'data-theme-picker' in dict(attrs)
                elif self.in_picker and tag == 'option':
                    self.has_theme = True

            def handle_data(self, data):
                if self.inside:
                    self.text += data

            def handle_endtag(self, tag):
                if tag == 'header':
                    self.inside = False
                elif self.inside and tag == 'a':
                    label = ' '.join(self.text[self.link_start:].split())
                    self.links[label] = self.href
                elif tag == 'select':
                    self.in_picker = False

        slug = self.scratch.upload('trail.html', '<p>Trail</p>', '--title', 'Trail', '--repo', 'field-notes')
        # Uploads in one second can sort in any order. Give the viewer both neighbors.
        for day, item in enumerate((self.html, slug, self.markdown), 1):
            path = self.scratch.store / item / 'meta.json'
            path.write_text(json.dumps(json.loads(path.read_text()) | {'createdAt': f'2026-01-0{day}T00:00:00Z'}))
        _, _, body = request(self.port, '/v/' + slug)
        header = Header()
        header.feed(body.decode())
        expected = {'Artifactr': '/artifactr', 'Newer': '/v/' + self.markdown, 'Older': '/v/' + self.html,
                    'Download': '/d/' + slug, 'Open alone': '/a/' + slug, 'Log out': '/logout'}
        for label, href in expected.items():
            self.assertEqual(href, header.links.get(label), label)
        self.assertTrue(header.has_theme)
        for fact in ('HTML', 'trail.html', 'field-notes', '2026-01-02T00:00:00Z'):
            self.assertIn(fact, header.text)

    def test_the_theme_of_a_markdown_view_is_one_fixed_name_and_no_other_query_text(self):
        class Root(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag == 'html':
                    self.attrs = {name: value or '' for name, value in attrs}

        mark = 'q7k'
        cases = {'': None, '?thumb&theme=torch-light': 'torch-light', f'?theme={mark}': None,
                 f'?theme=torch-dark%22{mark}': None, f'?theme=torch-dark&theme={mark}': None}
        # The names of Walkr, not the list of the server under test; one fixed name in a tree with no Walkr.
        themes = walkr_themes() if (ROOT / 'packages/walkr/src/theme.js').is_file() else ['torch-dark']
        cases |= {f'?theme={theme}': theme for theme in themes}
        for query, expected in cases.items():
            status, _, body = request(self.port, '/a/' + self.markdown + query)
            self.assertEqual(200, status, query)
            root = Root()
            root.feed(body.decode())
            self.assertEqual(expected, root.attrs.get('data-theme'), query)
            self.assertNotIn(mark.encode(), body, query)
        # An HTML artifact goes out as stored, with each query.
        self.assertEqual(self.uploaded['page.html'].encode(), request(self.port, f'/a/{self.html}?theme=torch-dark')[2])

    def test_the_theme_list_of_a_page_has_the_themes_of_walkr_in_their_order(self):
        class Picker(HTMLParser):
            def __init__(self):
                super().__init__()
                self.values, self.inside = [], False

            def handle_starttag(self, tag, attrs):
                if tag == 'select':
                    self.inside = 'data-theme-picker' in dict(attrs)
                elif tag == 'option' and self.inside:
                    self.values.append(dict(attrs).get('value'))

            def handle_endtag(self, tag):
                self.inside = self.inside and tag != 'select'

        if not (ROOT / 'packages/walkr/src/theme.js').is_file():
            self.skipTest('packages/walkr is absent')
        status, _, body = request(self.port, '/artifactr')
        self.assertEqual(200, status)
        picker = Picker()
        picker.feed(body.decode())
        self.assertEqual(walkr_themes(), picker.values)

    def test_a_bad_slug_or_a_dot_dot_path_reads_nothing_outside_the_store(self):
        # An artifact folder with a valid slug name beside the store, and a link to it inside the store. Its
        # meta.json names the slug of the link, so only the refusal of the link keeps it out.
        outside = self.scratch.store.parent / ('o' * 32)
        outside.mkdir()
        (outside / 'source').write_text(MARKER + '\n')
        (outside / 'meta.json').write_text(json.dumps({
            'slug': 'l' * 32, 'title': MARKER, 'fileName': 'x.md', 'contentType': 'text/markdown', 'repo': None,
            'createdAt': '2026-01-01T00:00:00Z', 'byteSize': 20}))
        (self.scratch.store / ('l' * 32)).symlink_to(outside)
        # The server decodes no `%`, so an encoded path takes the same code path as a short slug. A file of the web
        # directory that is not in the list of static files gets 404 too.
        paths = ['/a/short', '/a/../' + 'o' * 32, '/a/' + 'l' * 32, '/v/' + 'l' * 32, '/static/../servr_server.py',
                 '/static/vendor/highlight-LICENSE']
        for path in paths:
            status, _, body = request(self.port, path)
            self.assertEqual(404, status, path)
            self.assertNotIn(MARKER.encode(), body, path)
        self.assertNotIn(MARKER.encode(), request(self.port, '/artifactr')[2])

    def test_a_download_has_the_stored_bytes_the_attachment_and_the_sandbox_without_scripts(self):
        for slug, name in ((self.html, 'page.html'), (self.markdown, 'notes.md')):
            status, headers, body = request(self.port, '/d/' + slug)
            self.assertEqual(200, status)
            self.assertEqual(self.uploaded[name].encode('utf-8'), body)
            self.assertEqual(f'attachment; filename="{name}"', headers['content-disposition'])
            directives = {part.split()[0]: part.split()[1:]
                          for part in headers['content-security-policy'].split(';') if part.strip()}
            self.assertEqual([], directives['sandbox'])
            self.assertEqual('nosniff', headers['x-content-type-options'])

    def test_a_file_name_with_a_quote_a_line_break_and_a_path_adds_no_header(self):
        meta_file = self.scratch.store / self.html / 'meta.json'
        meta = json.loads(meta_file.read_text())

        def file_name(name, extended=None):
            meta_file.write_text(json.dumps({**meta, 'fileName': name}))
            status, headers, _ = request(self.port, '/d/' + self.html)
            self.assertEqual(200, status, name)
            self.assertNotIn('x-added-mark', headers, name)
            # `filename` holds only safe characters; the whole name may follow in an encoded `filename*`.
            match = re.fullmatch(r'attachment; filename="([A-Za-z0-9._-]*)"'
                                 r"(?:; filename\*=UTF-8''([A-Za-z0-9%!#$&+.^_`|~-]+))?",
                                 headers['content-disposition'])
            self.assertIsNotNone(match, headers['content-disposition'])
            # A name with another character must give the stored name back from `filename*`, whatever the escapes.
            if extended is not None:
                self.assertIsNotNone(match.group(2), headers['content-disposition'])
                self.assertEqual(extended, unquote(match.group(2), errors='strict'))
            return match.group(1)

        cleaned = file_name('dir/sub\\a"b\r\nx-added-mark: 1\r\n\r\nc.html')
        self.assertTrue(cleaned.endswith('.html'), cleaned)
        self.assertEqual('my_report.html', file_name('my report.html', 'my report.html'))
        self.assertEqual('Q4__draft_.md', file_name('Q4 "draft".md', 'Q4 "draft".md'))
        # A hidden name, a name of dots and spaces and a name too long for a file system get the slug fallback.
        for name in ('.report.md', '...', '. . .', 'report.', 'x' * 201 + '.html'):
            self.assertEqual(self.html + '.html', file_name(name), name)

    def test_a_post_to_a_download_gets_405_and_an_unknown_slug_gets_404(self):
        self.assertEqual(405, request(self.port, '/d/' + self.html, method='POST')[0])
        for path in ('/d/' + 'u' * 32, '/d/short'):
            self.assertEqual(404, request(self.port, path)[0], path)
        meta_file = self.scratch.store / self.html / 'meta.json'
        meta_file.write_text(json.dumps({**json.loads(meta_file.read_text()), 'contentType': ['text/html']}))
        self.assertEqual(404, request(self.port, '/d/' + self.html)[0])

    def test_each_page_address_answers_and_each_file_that_a_page_links_exists(self):
        linked = set()
        for path in ('/', '/artifactr', '/v/' + self.html, '/v/' + self.markdown, '/a/' + self.html,
                     '/a/' + self.markdown, '/d/' + self.html):
            status, _, body = request(self.port, path)
            self.assertEqual(200, status, path)
            linked.update(re.findall(r'(?:src|href)="(/static/[^"?]+)', body.decode()))
        # The index page links its style and its script, and a script names each module that it imports.
        self.assertTrue(linked)
        for path in sorted(linked):
            status, _, body = request(self.port, path)
            self.assertEqual(200, status, path)
            for module in re.findall(r'from "(/static/[^"]+)"', body.decode()):
                self.assertEqual(200, request(self.port, module)[0], module)

    def test_only_the_current_static_url_is_immutable(self):
        path = '/static/theme.css'
        _, _, page = request(self.port, '/artifactr')
        status, headers, body = request(self.port, path)
        self.assertEqual((200, 'no-cache'), (status, headers['cache-control']))
        match = re.search(rf'href="{re.escape(path)}\?v=([^"&]+)"', page.decode())
        self.assertIsNotNone(match)
        version = match.group(1)
        wrong = ('0' if version[0] != '0' else '1') + version[1:]
        for value, policy in ((version, 'public, max-age=31536000, immutable'), (wrong, 'no-cache')):
            status, current, content = request(self.port, f'{path}?v={value}')
            self.assertEqual((200, policy), (status, current['cache-control']))
            self.assertEqual(headers['etag'], current['etag'])
            self.assertEqual(body, content)

    def test_static_gzip_matches_plain_and_revalidates_with_304(self):
        status_plain, _, plain = request(self.port, '/static/theme.css', headers={'Accept-Encoding': 'identity'})
        status_gz, headers_gz, compressed = request(self.port, '/static/theme.css', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual((200, 200), (status_plain, status_gz))
        self.assertTrue(headers_gz.get('etag'))
        self.assertEqual(plain, gzip.decompress(compressed))
        status_304, headers_304, body_304 = request(self.port, '/static/theme.css',
                                                    headers={'If-None-Match': headers_gz['etag'],
                                                             'Accept-Encoding': 'gzip'})
        self.assertEqual(304, status_304)
        self.assertEqual(b'', body_304)
        self.assertEqual('no-cache', headers_304.get('cache-control'))
        self.assertEqual(headers_gz['etag'], headers_304.get('etag'))
        self.assertEqual('Accept-Encoding', headers_304.get('vary'))

    def test_a_post_to_a_page_gets_405(self):
        for path in ('/', '/artifactr', '/walkr'):
            self.assertEqual(405, request(self.port, path, method='POST')[0], path)


def walkr_themes():
    """The value of each theme of THEMES of packages/walkr/src/theme.js, in its order."""
    names = re.search(r'\bTHEMES\s*=[^\[]*\[([^\]]*)\]', (ROOT / 'packages/walkr/src/theme.js').read_text())
    return re.findall(r'\bvalue\s*:\s*["\'`]([^"\'`]*)["\'`]', names.group(1))


def theme_rules(path):
    """Each rule of a theme file: (its selectors, the themes that they name, its declarations of color-scheme and of
    custom properties: name -> value)."""
    css = re.sub(r'/\*.*?\*/', '', path.read_text(), flags=re.S)
    return [([part.strip() for part in re.split(r',(?![^(]*\))', head)], re.findall(r'data-theme="([a-z-]+)"', head),
             dict(re.findall(r'(color-scheme|--[a-z0-9-]+):\s*([^;]+);', body)))
            for head, body in re.findall(r'([^{}]+)\{([^}]*)\}', css)]


class ThemeTests(unittest.TestCase):
    def test_each_theme_of_the_artifactr_pages_and_of_the_memory_viewer_has_the_palette_of_walkr(self):
        """The servr package has its own copy of the palettes of Walkr, because it works with no Walkr; the memory
        viewer has one too, because it loads no file of another package. The own block of each theme is the same in
        Walkr and in a copy; the memory copy leaves the chat tokens out. The bare :root block of Walkr (Original Light
        and the fonts) has its values in a copy in the bare :root block (the fonts) and the Original Light block, which
        names each theme but Torch Light."""
        walkr = ROOT / 'packages/walkr/src/theme.css'
        if not walkr.is_file():
            self.skipTest('packages/walkr is absent')
        copies = [ROOT / 'packages/servr/server/web/theme.css']
        memory = ROOT / 'packages/memory/ui/theme.css'
        if (ROOT / 'packages/memory').is_dir():
            copies.append(memory)
        themes = walkr_themes()
        self.assertTrue(themes)
        source = theme_rules(walkr)
        # The width of the rail and the marks of Compare: the copies leave them out, as no page of theirs uses them.
        left_out = {'--rail-w', '--keep', '--discard', '--mark-fg', '--keep-soft', '--discard-soft'}

        def own(rules, theme):
            selector = f':root[data-theme="{theme}"]'
            return next((declared for selectors, _, declared in rules if selector in selectors), {})
        for copy in copies:
            rules, name = theme_rules(copy), str(copy.relative_to(ROOT))
            fonts = next(declared for selectors, _, declared in rules if selectors == [':root'])
            named, base = next((names, declared) for _, names, declared in rules if 'light' in names)
            self.assertEqual(set(themes) - {'torch-light'}, set(named), name)
            light = {**fonts, **base}
            for token, value in next(declared for selectors, _, declared in source if selectors == [':root']).items():
                if token not in left_out:
                    self.assertEqual(value, light.get(token), (name, token))
            for theme in themes:
                expected = own(source, theme)
                if copy == memory:
                    # The memory viewer has no chat page.
                    expected = {token: value for token, value in expected.items() if not token.startswith('--chat-')}
                self.assertEqual(expected, own(rules, theme), (name, theme))


class FakeWalkr(http.server.BaseHTTPRequestHandler):
    """A live Walkr server: /health answers with the PID of the test process and the current protocol."""

    def do_GET(self):
        body = json.dumps({'ok': True, 'pid': getattr(self.server, 'health_pid', os.getpid()), 'protocol': PROTOCOL}).encode()
        self.send_response(200 if self.path == '/health' else 404)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def values(data):
    """Each leaf value of a JSON value."""
    if isinstance(data, dict):
        return [v for item in data.values() for v in values(item)]
    if isinstance(data, list):
        return [v for item in data for v in values(item)]
    return [data]


def fake_walkr(test, scratch):
    """Walkr installed (a program walkr-compare on the PATH) and a live fake Walkr server with its record in the
    scratch home. The fake server answers with the PID of the test process: a signal to that PID ends the test run.
    Returns (the live server, its port, the token of the record)."""
    tools = scratch.base / 'bin'
    tools.mkdir()
    (tools / 'walkr-compare').write_text('#!/bin/sh\nexit 0\n')
    (tools / 'walkr-compare').chmod(0o755)
    scratch.env['PATH'] = f'{tools}:' + scratch.env['PATH']
    live = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FakeWalkr)
    test.addCleanup(live.server_close)
    threading.Thread(target=live.serve_forever, daemon=True).start()
    test.addCleanup(live.shutdown)
    # As the real record: the key `token`, 32 hex digits (packages/walkr/src/server.js).
    token = secrets.token_hex(16)
    walkr_port = live.server_address[1]
    record = scratch.home / '.human-review/server.json'
    record.parent.mkdir()
    record.write_text(json.dumps({'port': walkr_port, 'pid': os.getpid(), 'protocol': PROTOCOL, 'token': token}))
    return live, walkr_port, token


class WalkrTests(unittest.TestCase):
    def test_healthz_and_the_walkr_page_hold_no_value_of_the_walkr_record(self):
        scratch = Scratch(self)
        _, walkr_port, token = fake_walkr(self, scratch)
        scratch.servr_ok('start')
        status, _, body = request(scratch.port, '/healthz')
        self.assertEqual(200, status)
        data = json.loads(body)
        # The probe reached the fake server, so the record was read.
        self.assertEqual({'socket': 'open'}, data['walkr'])
        self.assertNotIn(token.encode(), body)
        self.assertEqual(scratch.port, data['port'])
        # pid and uid are numbers of the server process, and one can equal the Walkr port by chance.
        for value in values({key: item for key, item in data.items() if key not in ('pid', 'uid')}):
            if isinstance(value, str):
                self.assertNotIn(str(walkr_port), value)
            else:
                self.assertNotEqual(walkr_port, value)
        # The fake walkr-compare prints no address, so /walkr is the text page of a failed start.
        status, _, body = request(scratch.port, '/walkr')
        self.assertEqual(503, status)
        self.assertNotIn(token.encode(), body)
        self.assertNotIn(str(walkr_port).encode(), body)
        log = (scratch.state.parent / 'server.log').read_text()
        self.assertNotIn(token, log)


    def test_status_json_has_two_state_words_and_no_record_value_and_keep_walkr_spares_walkr(self):
        scratch = Scratch(self)
        _, walkr_port, token = fake_walkr(self, scratch)

        def status(expected):
            raw = scratch.servr_ok('--json', 'status').stdout
            self.assertNotIn(token, raw)
            data = json.loads(raw)
            self.assertEqual(expected, data['state'])
            self.assertEqual({'socket': 'open'}, data['walkr'])
            # The Walkr port is in no value: each number, also inside an address, is another number. The PID of the
            # server can equal the Walkr port by chance.
            for value in values({key: item for key, item in data.items() if key != 'pid'}):
                numbers = [int(n) for n in re.findall(r'[0-9]+', value)] if isinstance(value, str) else [value]
                self.assertNotIn(walkr_port, numbers)
        status('stopped')
        scratch.servr_ok('start')
        status('running')
        off = scratch.servr_ok('off', '--keep-walkr')
        self.assertNotIn(token, off.stdout + off.stderr)
        self.assertIsNone(health_pid(scratch.port))
        # off --keep-walkr sent no signal to the Walkr PID: that PID is this test process, and the test goes on.
        status('stopped')

    def test_off_stops_the_live_walkr_server_only_when_health_names_the_pid_of_the_record(self):
        scratch = Scratch(self)
        tools = scratch.base / 'bin'
        tools.mkdir()
        (tools / 'walkr-compare').write_text('#!/bin/sh\nexit 0\n')
        (tools / 'walkr-compare').chmod(0o755)
        scratch.env['PATH'] = f'{tools}:' + scratch.env['PATH']
        record = scratch.home / '.human-review/server.json'
        record.parent.mkdir()

        def child(code):
            process = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, text=True)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            if process.stdout:
                self.addCleanup(process.stdout.close)
            return process
        # A live Walkr server in its own process: /health names its own PID and the protocol of the kit.
        walkr = child('import http.server, json, os\n'
                      'class H(http.server.BaseHTTPRequestHandler):\n'
                      '    def do_GET(self):\n'
                      f'        body = json.dumps({{"ok": True, "pid": os.getpid(), "protocol": {PROTOCOL}}}).encode()\n'
                      '        self.send_response(200); self.send_header("Content-Length", str(len(body)))\n'
                      '        self.end_headers(); self.wfile.write(body)\n'
                      '    def log_message(self, *args): pass\n'
                      'server = http.server.HTTPServer(("127.0.0.1", 0), H)\n'
                      'print(server.server_address[1], flush=True)\n'
                      'server.serve_forever()\n')
        port = int(walkr.stdout.readline())
        # A record that names another process than the one that answers /health: that process gets no signal.
        other = child('import time\ntime.sleep(120)\n')
        record.write_text(json.dumps({'port': port, 'pid': other.pid, 'protocol': PROTOCOL, 'token': secrets.token_hex(16)}))
        record.chmod(0o600)
        scratch.servr_ok('start')
        scratch.servr_ok('off')
        self.assertIsNone(other.poll())
        self.assertIsNone(walkr.poll())
        # The process that answers /health and owns the port, but whose command is not the Walkr package of this clone.
        record.write_text(json.dumps({'port': port, 'pid': walkr.pid, 'protocol': PROTOCOL, 'token': secrets.token_hex(16)}))
        scratch.servr_ok('start')
        self.assertIn(str(walkr.pid), scratch.servr_ok('off').stdout)
        self.assertIsNone(health_pid(scratch.port))
        self.assertIsNone(walkr.poll())
        self.assertIsNone(other.poll())

    def live_walkr(self, scratch, package):
        """The real Walkr server of the package folder, with its record in the scratch home. Its Node program has the
        version in its name, as on Fedora."""
        node = scratch.base / 'node-22'
        if not node.exists():
            node.symlink_to(shutil.which('node'))
        process = subprocess.Popen([str(node), str(package / 'src/server-entry.js')], env=scratch.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        record = scratch.home / '.human-review/server.json'
        deadline = time.monotonic() + 20
        # Walkr writes the record first and makes it private after that; servr refuses a record that is not private.
        while not (record.exists() and f'"pid":{process.pid}' in record.read_text().replace(' ', '')
                   and not record.stat().st_mode & 0o077):
            if process.poll() is not None or time.monotonic() > deadline:
                self.fail('the Walkr server did not start')
            time.sleep(0.05)
        return process

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_off_stops_the_walkr_server_of_this_clone_and_spares_and_names_that_of_another_clone(self):
        # Linux, then macOS: no pidfd, no socket tables, and the output of ps. Only the exact argument list, which macOS
        # reads from the kernel, proves the clone: without it, off also spares the server of this clone. A kill command
        # shows only for the exact command of a Walkr server. This process gives the list: a Mac has no /proc.
        for macos, exact in ((False, True), (True, True), (True, False)):
            with self.subTest(macos=macos, exact=exact):
                scratch = Scratch(self)
                scratch.env['PATH'] = os.path.dirname(shutil.which('node')) + ':' + scratch.env['PATH']
                other = scratch.base / 'other/packages/walkr'
                shutil.copytree(ROOT / 'packages/walkr', other, ignore=shutil.ignore_patterns('node_modules', 'app'))

                def off(words):
                    if not macos:
                        return scratch.servr_ok('off').stdout
                    # The functions go before local_sockets and migrate import subprocess: subprocess of Python 3.15
                    # looks for pidfd_open one time, at its import, as on a Mac.
                    code = ('import os, runpy, signal, sys\n'
                            'for module, name in ((os, "pidfd_open"), (signal, "pidfd_send_signal")):\n'
                            '    if hasattr(module, name): delattr(module, name)\n'
                            f'sys.path.insert(0, {str(ROOT / "packages/servr/server")!r})\n'
                            'import local_sockets, migrate\n'
                            f'words = {words!r}\n'
                            'def arguments(pid):\n'  # as the kernel: no list for a process that ended
                            '    facts = migrate.process_facts(pid)\n'
                            '    entry = words and words[-1].split("=")[-1]\n'
                            '    return words if entry and facts and entry in " ".join(facts[1]) else None\n'
                            'migrate.mac_arguments = arguments\n'
                            'local_sockets.LINUX = False\n'
                            'isdir = os.path.isdir\n'
                            'os.path.isdir = lambda path: path != "/proc/self" and isdir(path)\n'
                            f'sys.argv = ["servr", "off"]\nrunpy.run_path({str(SERVR)!r}, run_name="__main__")\n')
                    done = subprocess.run([sys.executable, '-B', '-c', code], env=scratch.env, capture_output=True,
                                          text=True, timeout=60)
                    self.assertEqual(0, done.returncode, done.stderr)
                    return done.stdout
                spared = self.live_walkr(scratch, other)
                node, entry = spared.args
                # The last two are no Walkr server: a tool that reads the entry, and inline code that ends with the path.
                for words in ([[node, entry]] if exact else [[node, '/tmp/tool.js', entry],
                                                             [node, f'--eval=0 //# sourceURL={entry}']]):
                    said = off(words)
                    self.assertIn(f'kill {spared.pid}' if exact else f'ps -ww -p {spared.pid} ', said)
                    self.assertEqual(exact, 'kill ' in said)
                    self.assertNotIn('sourceURL', said)
                    self.assertIsNone(spared.poll())
                spared.kill()
                spared.wait()
                (scratch.home / '.human-review/server.json').unlink()
                own = self.live_walkr(scratch, ROOT / 'packages/walkr')
                said = off(own.args if exact else None)
                if exact:
                    own.wait(timeout=10)
                else:
                    self.assertIn(f'ps -ww -p {own.pid} ', said)
                    self.assertNotIn('kill ', said)
                    self.assertIsNone(own.poll())

    def test_off_spares_a_decoy_named_by_health_that_does_not_own_the_listener(self):
        scratch = Scratch(self)
        listener, port, _ = fake_walkr(self, scratch)
        decoy = subprocess.Popen(['sleep', '60'])
        self.addCleanup(decoy.wait)
        self.addCleanup(decoy.kill)
        listener.health_pid = decoy.pid
        record = scratch.home / '.human-review/server.json'
        record.write_text(json.dumps({'port': port, 'pid': decoy.pid, 'protocol': PROTOCOL}))
        record.chmod(0o600)
        scratch.servr_ok('off')
        self.assertIsNone(decoy.poll())

    def test_a_walkr_port_that_answers_byte_by_byte_leaves_healthz_fast_and_closed(self):
        scratch = Scratch(self)
        tools = scratch.base / 'bin'
        tools.mkdir()
        (tools / 'walkr-compare').write_text('#!/bin/sh\nexit 0\n')
        (tools / 'walkr-compare').chmod(0o755)
        scratch.env['PATH'] = f'{tools}:' + scratch.env['PATH']
        # A program on the recorded port: it reads the request, then sends one byte each 0.3 s and never ends. Each
        # byte comes before a socket timeout of 0.5 s, so only a deadline of the whole probe stops the probe.
        listener = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(listener.close)
        done = threading.Event()
        self.addCleanup(done.set)

        def trickle(connection):
            with connection:
                connection.recv(4096)
                try:
                    while not done.wait(0.3):
                        connection.sendall(b'H')
                except OSError:
                    pass

        def accept():
            # One thread for each connection: the probes at `start` must not hold the port for the next probe.
            while not done.is_set():
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                threading.Thread(target=trickle, args=(connection,), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()
        record = scratch.home / '.human-review/server.json'
        record.parent.mkdir()
        record.write_text(json.dumps({'port': listener.getsockname()[1], 'pid': os.getpid(), 'protocol': PROTOCOL,
                                      'agentToken': secrets.token_hex(32)}))
        scratch.servr_ok('start')
        began = time.monotonic()
        status, _, body = request(scratch.port, '/healthz')
        elapsed = time.monotonic() - began
        self.assertEqual(200, status)
        self.assertEqual({'socket': 'closed'}, json.loads(body)['walkr'])
        # The CLI reads /healthz with a timeout of 2 seconds.
        self.assertLess(elapsed, 2.0)

class RetentionTests(unittest.TestCase):
    def test_a_sweep_deletes_only_artifacts_older_than_the_setting(self):
        scratch = Scratch(self)
        old, new, broken = (scratch.upload(f'page{n}.html', f'<p>{n}</p>\n') for n in range(3))
        now = datetime.datetime.now(datetime.timezone.utc)

        def age(slug, days):
            meta_file = scratch.store / slug / 'meta.json'
            meta = json.loads(meta_file.read_text())
            meta['createdAt'] = (now - datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
            meta_file.write_text(json.dumps(meta))
        age(old, 30)
        age(new, 1)
        (scratch.store / broken / 'meta.json').write_text('not json')
        # Foreign entries: a file, and a folder with an old meta.json whose name is not a slug.
        (scratch.store / 'notes.txt').write_text('keep\n')
        (scratch.store / 'foreign').mkdir()
        (scratch.store / 'foreign' / 'meta.json').write_text(json.dumps({'slug': 'foreign',
                                                                          'createdAt': '2020-01-01T00:00:00Z'}))
        everything = sorted(path.name for path in scratch.store.iterdir())
        # The server sweeps at its start, before its first /healthz answer.
        scratch.servr_ok('start')
        scratch.servr_ok('off')
        self.assertEqual(everything, sorted(path.name for path in scratch.store.iterdir()))
        scratch.ok('retention', '7')
        scratch.servr_ok('start')
        scratch.servr_ok('off')
        self.assertEqual(sorted(name for name in everything if name != old),
                         sorted(path.name for path in scratch.store.iterdir()))


class StartOffTests(unittest.TestCase):
    def test_start_twice_gives_one_server_and_off_spares_a_decoy(self):
        scratch = Scratch(self)
        first = scratch.servr_ok('start')
        pid = health_pid(scratch.port)
        self.assertIsNotNone(pid)
        second = scratch.servr_ok('start')
        self.assertEqual(pid, health_pid(scratch.port))
        self.assertEqual(first.stdout.splitlines()[-1], second.stdout.splitlines()[-1])
        decoy = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
        self.addCleanup(decoy.wait)
        self.addCleanup(decoy.kill)
        saved = scratch.state.read_text()
        scratch.state.write_text(json.dumps({**json.loads(saved), 'pid': decoy.pid}))
        scratch.servr_ok('off')
        self.assertIsNone(decoy.poll())
        self.assertEqual(pid, health_pid(scratch.port))
        scratch.state.write_text(saved)
        scratch.servr_ok('off')
        self.assertIsNone(health_pid(scratch.port))
        self.assertIsNone(decoy.poll())

    def test_a_foreground_start_becomes_the_server_and_off_ends_it_with_exit_0(self):
        # The form of the systemd unit: the CLI process itself serves, with the PID of server.json, and holds no lock
        # that would block off.
        scratch = Scratch(self)
        child = subprocess.Popen([sys.executable, str(SERVR), 'start', '--foreground'], env=scratch.env,
                                 cwd=scratch.base, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        self.addCleanup(child.wait)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        for _ in range(100):
            if health_pid(scratch.port) == child.pid or child.poll() is not None:
                break
            time.sleep(0.1)
        self.assertEqual(child.pid, health_pid(scratch.port))
        self.assertEqual(child.pid, json.loads(scratch.state.read_text())['pid'])
        scratch.servr_ok('off', '--keep-walkr')
        self.assertEqual(0, child.wait(timeout=10))
        self.assertIsNone(health_pid(scratch.port))

    def test_the_server_listens_without_a_name_lookup(self):
        # A reverse lookup can wait on the network before the server listens (macOS). Here each lookup fails.
        scratch = Scratch(self)
        site = scratch.base / 'site'
        site.mkdir()
        (site / 'sitecustomize.py').write_text('import socket\n\ndef refuse(*args):\n'
                                               '    raise AssertionError("a name lookup")\n\n'
                                               'socket.getfqdn = socket.gethostbyaddr = refuse\n')
        log = scratch.base / 'server.log'
        program = ROOT / 'packages/servr/server/servr_server.py'
        with log.open('w') as out:
            server = subprocess.Popen([sys.executable, '-B', str(program), '--port', str(scratch.port)],
                                      env=scratch.env | {'PYTHONPATH': str(site)}, stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=out)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        for _ in range(100):
            if health_pid(scratch.port) == server.pid or server.poll() is not None:
                break
            time.sleep(0.1)
        self.assertEqual(server.pid, health_pid(scratch.port), log.read_text())

    def test_setup_with_a_port_and_no_config_asks_no_other_port(self):
        # With no config the old port is the default 6790, the server of the owner. Here each connection is logged
        # and refused, so the test sends nothing to a port.
        scratch = Scratch(self)
        home = scratch.base / 'empty-home'
        home.mkdir()
        site = scratch.base / 'site'
        site.mkdir()
        asked = scratch.base / 'asked'
        (site / 'sitecustomize.py').write_text(
            'import socket\n\ndef refuse(address, *args, **kwargs):\n'
            f'    with open({str(asked)!r}, "a") as log:\n'
            '        log.write(str(address[1]) + "\\n")\n'
            '    raise ConnectionRefusedError("refused by the test")\n\n'
            'socket.create_connection = refuse\n')
        done = scratch.servr('setup', '--port', str(scratch.port), HOME=str(home), PYTHONPATH=str(site))
        self.assertEqual(0, done.returncode, done.stderr)
        ports = set(asked.read_text().split()) if asked.exists() else set()
        self.assertLessEqual(ports, {str(scratch.port)})
        config = json.loads((home / '.config/tenant-servr/config.json').read_text())
        self.assertEqual(scratch.port, config['port'])

    def test_setup_refuses_another_port_while_the_server_of_this_home_runs(self):
        scratch = Scratch(self)
        scratch.servr_ok('start')
        path = scratch.home / '.config/tenant-servr/config.json'
        saved = path.read_bytes()
        done = scratch.servr('setup', '--port', str(free_port()))
        self.assertEqual(2, done.returncode, done.stderr)
        self.assertEqual(saved, path.read_bytes())
        scratch.servr_ok('off')

    def test_server_runs_without_phone_routes(self):
        scratch = Scratch(self)
        site = scratch.base / 'site'
        site.mkdir()
        (site / 'sitecustomize.py').write_text(
            'import importlib.abc, sys\n'
            'class BlockPhone(importlib.abc.MetaPathFinder):\n'
            '    def find_spec(self, name, path=None, target=None):\n'
            '        if name == "phone_routes":\n'
            '            raise ModuleNotFoundError(name)\n'
            'sys.meta_path.insert(0, BlockPhone())\n'
        )
        log = scratch.base / 'server.log'
        program = ROOT / 'packages/servr/server/servr_server.py'
        with log.open('w') as out:
            server = subprocess.Popen([sys.executable, '-B', str(program), '--port', str(scratch.port)],
                                      env=scratch.env | {'PYTHONPATH': str(site)}, stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=out)
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        for _ in range(100):
            if health_pid(scratch.port) == server.pid or server.poll() is not None:
                break
            time.sleep(0.1)
        self.assertEqual(server.pid, health_pid(scratch.port), log.read_text())
        status, _, body = request(scratch.port, '/healthz', token=False)
        self.assertEqual(200, status)
        health = json.loads(body)
        self.assertNotIn('chat', health['pages'])
        self.assertNotIn('chat', health['modules'])
        token = (scratch.state.parent / 'cli-token').read_text().strip()
        status, _, root_body = request(scratch.port, '/', headers={TOKEN_HEADER: token}, token=False)
        self.assertEqual(200, status)
        self.assertIn(b'/artifactr', root_body)
        self.assertNotIn(b'href="/chat"', root_body)
        status, _, _ = request(scratch.port, '/chat', headers={TOKEN_HEADER: token}, token=False)
        self.assertEqual(404, status)


class RemoteStoreTests(unittest.TestCase):
    """The key `remote`: upload, list, delete and open work on the store of another computer. The test seam replaces
    ssh with a fake that runs the remote command under a second scratch home."""

    def setUp(self):
        self.scratch = scratch = Scratch(self)
        self.remote = scratch.base / 'remote'
        (self.remote / '.local/bin').mkdir(parents=True)
        # Not on the PATH of the test: the remote command finds the CLIs in ~/.local/bin.
        (self.remote / '.local/bin/artifactr').symlink_to(CLI)
        (self.remote / '.local/bin/servr').symlink_to(SERVR)
        self.remote_store = self.remote / '.local/share/tenant-artifactr/store'
        self.calls = scratch.base / 'ssh-calls'
        fake = scratch.base / 'fake-ssh'
        fake.write_text(FAKE_SSH)
        fake.chmod(0o755)
        scratch.env.update({'SERVR_SSH_COMMAND': shlex.quote(str(fake)), 'FAKE_SSH_HOME': str(self.remote),
                            'FAKE_SSH_LOG': str(self.calls)})
        # The remote home has a key `remote` too: a call without --here would forward the file again.
        remote_port = free_port()
        seed_config(self.remote, remote_port)
        self.assertEqual(0, scratch.servr('setup', '--port', str(remote_port), HOME=str(self.remote)).returncode)
        self.assertEqual(0, scratch.cli('setup', '--remote', 'computer-c', HOME=str(self.remote)).returncode)
        scratch.ok('setup', '--remote', 'computer-b')
        self.page = scratch.base / 'page.html'
        self.page.write_text('<p>x</p>\n')

    def names(self, store):
        return sorted(path.name for path in store.iterdir()) if store.exists() else []

    def test_archive_checks_all_slugs_and_restore_returns_the_remote_item(self):
        slug = self.scratch.upload('page.html', '<p>one</p>')
        path = self.remote_store / slug / 'meta.json'
        before = json.loads(path.read_text())
        self.assertEqual(2, self.scratch.cli('archive', slug, 'u' * 32).returncode)
        self.assertEqual(before, json.loads(path.read_text()))
        self.assertEqual('archived: ' + slug, self.scratch.ok('archive', slug).stdout.strip())
        stamp = json.loads(path.read_text())['archivedAt']
        self.assertIn('archived', self.scratch.ok('list').stdout.split())
        self.assertEqual([slug], [entry['slug'] for entry in json.loads(self.scratch.ok('--json', 'list').stdout)])
        self.scratch.upload('page.html', '<p>two</p>', '--replace', slug)
        self.assertEqual(stamp, json.loads(path.read_text())['archivedAt'])
        self.assertEqual('restored: ' + slug, self.scratch.ok('restore', slug).stdout.strip())
        self.assertNotIn('archivedAt', json.loads(path.read_text()))

    def test_a_title_with_shell_characters_arrives_as_text_and_runs_nothing(self):
        title = "q'; touch injected; '$(touch injected)`touch injected`\" \\"
        slug = self.scratch.upload('page.html', '<p>x</p>\n', '--title', title)
        meta = json.loads((self.remote_store / slug / 'meta.json').read_text())
        self.assertEqual(title, meta['title'])
        for folder in (self.remote, self.scratch.base):
            self.assertFalse((folder / 'injected').exists(), folder)

    def test_with_remote_the_file_goes_only_to_the_remote_store_and_here_keeps_it_local(self):
        slug = self.scratch.upload('page.html', '<p>one</p>\n')
        self.scratch.upload('page.html', '<p>two</p>\n', '--replace', slug)
        self.assertEqual([slug], self.names(self.remote_store))
        self.assertEqual(b'<p>two</p>\n', (self.remote_store / slug / 'source').read_bytes())
        self.assertEqual([], self.names(self.scratch.store))
        out = self.scratch.ok('--here', 'upload', str(self.page)).stdout
        here = next(line for line in out.splitlines() if line.startswith('slug:')).split(':', 1)[1].strip()
        self.assertEqual([here], self.names(self.scratch.store))
        self.assertEqual([slug], self.names(self.remote_store))

    def test_setup_refuses_a_destination_that_is_not_plain_and_delete_checks_each_slug_here(self):
        config = self.scratch.home / '.config/tenant-servr/config.json'
        before = config.read_bytes()
        for bad in ('-oProxyCommand=x', 'computer b', 'computer;x', 'computer$(x)', 'user@-x'):
            self.assertEqual(2, self.scratch.cli('setup', '--remote=' + bad).returncode, bad)
            self.assertEqual(before, config.read_bytes(), bad)
        self.assertEqual(2, self.scratch.cli('delete', 'a' * 32, 'not-a-slug').returncode)
        self.assertFalse(self.calls.exists())

    def test_no_connection_stops_the_upload_with_exit_3_and_stores_nothing(self):
        done = self.scratch.cli('upload', str(self.page), FAKE_SSH_EXIT='255')
        self.assertEqual(3, done.returncode, done.stderr)
        self.assertTrue(self.calls.exists())
        self.assertEqual([], self.names(self.remote_store))
        self.assertEqual([], self.names(self.scratch.store))

    def test_a_cut_stream_is_not_stored_as_the_file(self):
        """A connection that ends in the middle of the stream gives the remote command the first bytes only."""
        done = self.scratch.cli('upload', str(self.page), FAKE_SSH_CUT='4')
        self.assertEqual(3, done.returncode, done.stderr)
        self.assertEqual([], self.names(self.remote_store))
        self.assertEqual([], self.names(self.scratch.store))

    def test_the_scan_runs_here_first_and_a_failing_scan_sends_nothing(self):
        done = self.scratch.cli('upload', str(self.page), ARTIFACTR_SCAN_COMMAND='false')
        self.assertEqual(5, done.returncode, done.stderr)
        self.assertFalse(self.calls.exists())
        self.assertEqual([], self.names(self.remote_store))


class EventsTests(unittest.TestCase):
    """The event channel /events/v2 of servr (packages/servr/docs/events.md)."""

    def setUp(self):
        self.scratch = Scratch(self)
        self.scratch.servr_ok('start')
        self.token_file = Path(json.loads(self.scratch.servr_ok('--json', 'status').stdout)['events']['token_file'])
        text = self.token_file.read_text()
        self.token = text.strip()

    def open(self, headers, path='/events/v2'):
        connection = http.client.HTTPConnection('127.0.0.1', self.scratch.port, timeout=30)
        self.addCleanup(connection.close)
        connection.request('GET', path, headers=headers)
        return connection.getresponse()

    def stream(self, last=None):
        headers = {'Authorization': 'Bearer ' + self.token}
        if last:
            headers['Last-Event-ID'] = last
        reply = self.open(headers)
        self.assertEqual(200, reply.status)
        return reply

    def message(self, reply):
        """The next message of the stream: (event, id, data). A comment line of the server is skipped."""
        event = ident = data = None
        while True:
            line = reply.fp.readline().decode().rstrip('\n')
            if line.startswith('event: '):
                event = line[7:]
            elif line.startswith('id: '):
                ident = line[4:]
            elif line.startswith('data: '):
                data = json.loads(line[6:])
            elif not line and event:
                return event, ident, data

    def test_a_request_without_the_token_or_with_a_wrong_token_is_refused(self):
        self.assertEqual(0o600, self.token_file.stat().st_mode & 0o777)
        wrong = 'f' * len(self.token)
        for headers in ({}, {'Authorization': 'Bearer ' + wrong}, {'Authorization': 'Bearer'},
                        {'Authorization': 'Basic ' + self.token}, {'X-Human-Review-Token': self.token}):
            reply = self.open(headers)
            self.assertEqual(401, reply.status, headers)
            self.assertNotIn(self.token, reply.read().decode())
        # The token opens the channel only in the header: a path with a query is not the channel.
        self.assertEqual(404, self.open(signed(self.scratch.port, {}), '/events/v2?token=' + self.token).status)
        # The token is in no status answer and in no log line.
        self.assertNotIn(self.token, self.scratch.servr_ok('--json', 'status').stdout
                         + self.scratch.servr_ok('status').stdout)
        status, _, body = request(self.scratch.port, '/healthz')
        self.assertNotIn(self.token, body.decode())
        self.assertNotIn(self.token, (self.scratch.home / '.local/state/tenant-servr/server.log').read_text())

    def test_a_request_of_a_web_page_is_refused_also_with_the_token(self):
        auth = {'Authorization': 'Bearer ' + self.token}
        origin = f'http://127.0.0.1:{self.scratch.port}'
        for headers in ({'Origin': origin}, {'Origin': 'null'}, {'Sec-Fetch-Site': 'same-origin'}):
            self.assertEqual(403, self.open(auth | headers).status, headers)
        # Without the token the page check still comes first.
        self.assertEqual(403, self.open({'Origin': origin}).status)

    def test_a_connected_client_gets_the_state_and_then_the_event_of_an_upload(self):
        reply = self.stream()
        event, ident, state = self.message(reply)
        self.assertEqual('state', event)
        self.assertEqual({'count': 0}, state['artifactr'])
        self.assertEqual(f'{state["epoch"]}-{state["seq"]}', ident)
        self.assertEqual('running', state['modules']['artifactr'])
        slug = self.scratch.upload('report.html', '<h1>Report</h1>', '--title', 'First report')
        event, ident, added = self.message(reply)
        self.assertEqual(('artifact.added', slug, 'First report'), (event, added['id'], added['title']))
        self.assertGreater(added['seq'], state['seq'])
        self.assertEqual(f'{state["epoch"]}-{added["seq"]}', ident)
        self.scratch.ok('delete', slug)
        event, _, removed = self.message(reply)
        self.assertEqual(('artifact.removed', slug), (event, removed['id']))

    def test_a_client_that_comes_back_gets_the_missed_events_or_the_full_state(self):
        first = self.stream()
        _, ident, state = self.message(first)
        first.close()
        # No client is connected while this artifact arrives.
        slug = self.scratch.upload('later.html', '<h1>Later</h1>')
        back = self.stream(last=ident)
        event, _, added = self.message(back)
        self.assertEqual(('artifact.added', slug), (event, added['id']))
        back.close()
        # An ID of another server run, or of an event that this run never sent: the full state.
        for last in ('0' * 12 + '-3', f'{state["epoch"]}-{state["seq"] + 50}', 'not-an-id'):
            again = self.stream(last=last)
            event, _, full = self.message(again)
            self.assertEqual(('state', {'count': 1}), (event, full['artifactr']), last)
            again.close()


class MemoryPassTests(unittest.TestCase):
    """The pass of the section /memory to the memory viewer (packages/servr/server/memory_front.py)."""

    @classmethod
    def setUpClass(cls):
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ROOT / 'packages/servr/server'))
        import memory_front
        cls.front = memory_front

    def test_the_pass_takes_only_the_listed_paths_and_refuses_each_escape(self):
        listed = self.front.listed
        for method, path in (('GET', '/memory/'), ('GET', '/memory/app.js'), ('GET', '/memory/logo-okknow.svg'),
                             ('GET', '/memory/api/sources'), ('GET', '/memory/api/overview?refresh=1'),
                             ('GET', '/memory/api/search?q=release+notes&sources=okknow%2Chermes&limit=10'),
                             ('GET', '/memory/api/sources/openviking-bob/browse?path=a%2Fb&offset=0'),
                             ('GET', '/memory/api/sources/hermes/item?id=store%2Fuser%231'),
                             ('POST', '/memory/api/sources/agentcore/review')):
            self.assertTrue(listed(method, path), path)
        other = 'example' + '.invalid'
        for method, path in (
                # A dot segment, plain and encoded, and a double slash.
                ('GET', '/memory/../healthz'), ('GET', '/memory/api/../../healthz'), ('GET', '/memory/%2e%2e/healthz'),
                ('GET', '/memory/api/sources/..%2f..%2fx/browse'), ('GET', '/memory//api/sources'),
                ('GET', '//memory/api/sources'), ('GET', '/memory/api//sources'),
                # An absolute address in the path, a host in the path, a backslash and a fragment.
                ('GET', f'/memory/http://{other}/x'), ('GET', f'http://{other}/memory/'), ('GET', f'/memory/@{other}/'),
                ('GET', '/memory/api\\sources'), ('GET', '/memory/api/sources#x'), ('GET', '/memory/api/sources?a=b#c'),
                # A query on the page or on a file, a query with a character outside an encoded form, another
                # prefix, a path that the viewer has but the page does not use, and a wrong method.
                ('GET', '/memory/?next=x'), ('GET', '/memory/app.js?v=1'), ('GET', '/memory/api/sources?a=b c'),
                ('GET', '/memory/api/sources?a=<x>'), ('GET', '/memoryx/api/sources'), ('GET', '/memory'),
                ('GET', '/memory/healthz'), ('GET', '/memory/api/cache/clear'), ('POST', '/memory/api/cache/clear'),
                ('GET', '/memory/api/sources/UPPER/browse'), ('GET', '/memory/api/sources/a/b/browse'),
                ('POST', '/memory/api/sources'), ('POST', '/memory/api/sources/x/review?x=1'),
                ('GET', '/memory/api/sources/x/review'), ('PUT', '/memory/'), ('DELETE', '/memory/api/sources')):
            self.assertFalse(listed(method, path), path)

    def test_the_pass_goes_only_to_the_child_with_the_secret_and_gives_no_redirect_back(self):
        other = 'example' + '.invalid'
        got = []

        class FakeChild(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                got.append((self.command, self.path, dict(self.headers)))
                redirect = self.path.startswith('/api/overview')
                body = b'{"mode":"sample"}'
                self.send_response(302 if redirect else 200)
                if redirect:
                    self.send_header('Location', f'http://{other}/x')
                self.send_header('Content-Type', 'application/json')
                self.send_header('Set-Cookie', 'a=b')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass
        child = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FakeChild)
        self.addCleanup(child.server_close)
        threading.Thread(target=child.serve_forever, daemon=True).start()
        self.addCleanup(child.shutdown)
        port, secret = child.server_address[1], secrets.token_hex(32)
        status, back, _ = self.front.forward('GET', '/memory/api/sources?x=1', {'Host': '127.0.0.1:1'}, b'', port, secret)
        self.assertEqual(200, status)
        # The child gets the path below the prefix and the secret of the parent; no cookie header comes back.
        self.assertEqual(('GET', '/api/sources?x=1'), got[0][:2])
        self.assertEqual(secret, got[0][2].get(self.front.PARENT_HEADER))
        self.assertNotIn('set-cookie', back)
        # A redirect of the child is no answer of the pass.
        with self.assertRaises(Exception):
            self.front.forward('GET', '/memory/api/overview', {}, b'', port, secret)


if __name__ == '__main__':
    unittest.main()

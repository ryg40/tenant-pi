#!/usr/bin/env python3
"""Load Servr pages in a browser with a phone profile and print paint times, blocking time, requests, bytes and the
WebSockets of each page. Read-only.

Usage: servr_phone.py --cdp <host:port> [--host 127.0.0.1] [--port 6790] [--runs 3] [--window 5] [--json]
                      <page> [<page> ...]

`--cdp` is the DevTools address of a browser that the run may drive: a separate browser with its own profile on a
loopback address, never the browser of a person. Each page is a path of the allow-list of servr_measure.py, for
example /chat or /chat/t/<address>.

Each run of a page: a new browser context (an empty cache, no cookie, no service worker), the phone profile, one
navigation to a data: page, the first view (until the load event and `--window` seconds more), a repeat view in the
same tab, and the context closes. The table gives the median of the first views; `--json` gives each view.

Sign-in: one POST /login with the admin key of the store that the verifier of the server names
($XDG_CONFIG_HOME/tenant-servr/admin-login.json), as the login form does. Each browser context gets the session
cookie. The key and the cookie stay in memory and are never printed. The script never rotates the key and never
requests /logout: the session ends when it expires.

Safety: one DevTools Fetch block of the whole browser fails each request to a path of STATE_PATHS of servr_measure.py
(the paths whose request changes state) before it leaves the browser, also from a page that closes. Leading slashes
fold to one, as Servr folds them. Fetch does not see a WebSocket, so a script in the page and in each frame and worker
that it starts (also a shared or a service worker) refuses a WebSocket to such a path; a new frame or worker waits for
the script. The run stops when the block cannot be set, and when a view still reached such a path.

Exit 2 is a refusal of the arguments or of the key store; exit 3 is a browser, a login or a page that does not answer
as expected.
"""
import argparse
import http.client
import importlib.util
import json
import os
from pathlib import Path
import select
import statistics
import sys
import time
from urllib.parse import urlencode, urlsplit

# The script imports code of the kit (servr_measure.py, the login and WebSocket code of Servr) and writes no cache file
# next to it.
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import servr_measure as measure  # noqa: E402

SERVER_DIR = HERE.parent / 'packages' / 'servr' / 'server'
# The Lighthouse mobile profile with DevTools throttling: a round trip of 150 ms x 3.75, 1.6 Mbit/s down and
# 750 kbit/s up, x 0.9.
LATENCY_MS = 562.5
DOWN_BPS = 1474.56 * 1024 / 8
UP_BPS = 675 * 1024 / 8
CPU = 4
VIEW = {'width': 390, 'height': 844, 'deviceScaleFactor': 3, 'mobile': True, 'screenWidth': 390, 'screenHeight': 844}
TOUCH_POINTS = 5
UA = ('Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/157.0.0.0 Mobile Safari/537.36')
PLATFORM = 'Linux armv8l'
TIMEOUT = 90
MESSAGE_LIMIT = 1 << 26
OBSERVERS = """
window.__m = {lcp: 0, lt: [], fcp: 0};
new PerformanceObserver(l => { for (const e of l.getEntries()) window.__m.lcp = e.renderTime || e.startTime; })
  .observe({type: 'largest-contentful-paint', buffered: true});
new PerformanceObserver(l => { for (const e of l.getEntries()) window.__m.lt.push([e.startTime, e.duration]); })
  .observe({type: 'longtask', buffered: true});
new PerformanceObserver(l => {
  for (const e of l.getEntries()) if (e.name === 'first-contentful-paint') window.__m.fcp = e.startTime;
}).observe({type: 'paint', buffered: true});
"""
CLOSED = 'Inspected target navigated or closed'  # the error of Chrome for a call to a frame or worker that closed
AUTO_ATTACH = {'autoAttach': True, 'waitForDebuggerOnStart': True, 'flatten': True}
# Runs in each frame and worker before its scripts: a WebSocket to a blocked path throws (%s: the blocked paths).
SOCKET_GUARD = """(() => {
  'use strict';
  const blocked = %s;
  if (!globalThis.WebSocket) return;
  globalThis.WebSocket = new Proxy(globalThis.WebSocket, {construct(target, args) {
    const path = new URL(String(args[0]), location.href).pathname.replace(/^\\/+/, '/');
    if (blocked.some((p) => path.startsWith(p))) throw new DOMException('blocked: ' + path, 'SecurityError');
    return Reflect.construct(target, args);
  }});
})();
"""
READ = """JSON.stringify({m: window.__m, vis: document.visibilityState,
 elements: document.getElementsByTagName('*').length, path: location.pathname,
 nav: (() => {
   const n = performance.getEntriesByType('navigation')[0];
   return n ? {ttfb: n.responseStart, dcl: n.domContentLoadedEventEnd, load: n.loadEventEnd, status: n.responseStatus}
     : null;
 })()})"""

Refused = measure.Refused


def folded(url):
    """The path of `url` with its leading slashes folded to one, as Servr folds them: //walkr is /walkr."""
    return '/' + urlsplit(url).path.lstrip('/')


def bracket(host):
    """The host as a URL names it: an IPv6 address in brackets."""
    return f'[{host}]' if ':' in host else host


def servr_module(name):
    """A module of the Servr server code of this checkout, or of a copy with the same folder layout. It loads from
    its file under the name servr_<name>, so a package of the same name elsewhere on the path cannot take its place.
    key_store.py imports login.py by name, so the folder goes on the path too."""
    if f'servr_{name}' in sys.modules:
        return sys.modules[f'servr_{name}']
    path = SERVER_DIR / f'{name}.py'
    if not path.is_file():
        raise Refused(2, f'no Servr code: {path}')
    if str(SERVER_DIR) not in sys.path:
        sys.path.insert(1, str(SERVER_DIR))
    spec = importlib.util.spec_from_file_location(f'servr_{name}', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Socket:
    """The DevTools socket: the WebSocket client of Servr (websocket.py), read and written with a deadline."""

    def __init__(self, url):
        self.lib = servr_module('websocket')
        parts = urlsplit(url)
        try:
            self.ws = self.lib.connect(parts.hostname, parts.port, parts.path, MESSAGE_LIMIT, timeout=10)
        except self.lib.Refused as error:
            raise Refused(3, f'the DevTools socket: {error}') from None
        self.texts = []

    def send(self, text):
        self.ws.queue(self.lib.TEXT, text.encode('utf-8'))
        deadline = time.monotonic() + 30
        while self.ws.outbox and not self.ws.gone:
            if time.monotonic() > deadline:
                raise TimeoutError('the DevTools socket takes no more data')
            select.select([], [self.ws.sock], [], 1)
            self.ws.flush()
        if self.ws.gone:
            raise ConnectionError('the DevTools socket closed')

    def recv(self, timeout):
        """The next text message, or None after `timeout` seconds. A part that came before stays for the next call."""
        deadline = time.monotonic() + timeout
        while not self.texts:
            self.texts += [payload.decode('utf-8') for opcode, payload in self.ws.frames() if opcode == self.lib.TEXT]
            if self.texts:
                break
            if self.ws.ended or self.ws.closing:
                raise ConnectionError('the DevTools socket closed')
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            if select.select([self.ws.sock], [], [], left)[0]:
                self.ws.receive()
        return self.texts.pop(0)

    def close(self):
        self.ws.close()
        self.ws.flush()
        self.ws.shut()
        self.ws.sock.close()


class Browser:
    """One DevTools connection: calls by id, the events that come between them, and the block of STATE_PATHS.
    `refuse(url)` and `guard` (the script of each frame and worker) replace that block for another page set, for
    example scripts/walkr_phone.py, which blocks each request outside its scratch servers."""

    def __init__(self, host, port, refuse=None, guard=None):
        # A direct connection: urllib would send this loopback request to the HTTP_PROXY of the environment.
        connection = http.client.HTTPConnection(host, port, timeout=10)
        try:
            connection.request('GET', '/json/version')
            self.version = json.loads(connection.getresponse().read())
        finally:
            connection.close()
        url = self.version.get('webSocketDebuggerUrl', '')
        if urlsplit(url).netloc != f'{bracket(host)}:{port}':
            raise Refused(3, f'the DevTools address {bracket(host)}:{port} gave a socket of another address')
        self.socket = Socket(url)
        self.counter = 0
        self.events, self.answers, self.blocked, self.gone = [], {}, set(), set()
        # A superset of STATE_PATHS with any host, port and leading slashes; receive() decides on the folded path.
        self.patterns = [{'urlPattern': f'*{path.lstrip("/")}*'} for path in measure.STATE_PATHS]
        self.guard = SOCKET_GUARD % json.dumps(measure.STATE_PATHS)
        self.refuse = lambda url: folded(url).startswith(measure.STATE_PATHS)
        if refuse is not None:
            # Each request pauses, and refuse() decides on the whole URL.
            self.patterns, self.guard, self.refuse = [{'urlPattern': '*'}], guard, refuse
        # One block for the whole browser: it sees each page, frame and worker and stays until the socket closes. Chrome
        # sends no Speculation Rules prefetch or prerender through Fetch; no Servr page has them, view() stops the run.
        self.call('Fetch.enable', patterns=self.patterns)
        # A shared worker belongs to no page: the browser session attaches it.
        self.call('Target.setAutoAttach', **AUTO_ATTACH, filter=[{'type': 'shared_worker'}])

    def send(self, method, sid=None, **params):
        self.counter += 1
        message = {'id': self.counter, 'method': method, 'params': params}
        if sid:
            message['sessionId'] = sid
        self.socket.send(json.dumps(message))
        return self.counter

    def call(self, method, sid=None, **params):
        return self.answer(self.send(method, sid, **params), method, sid)

    def answer(self, ident, method, sid=None):
        deadline = time.monotonic() + TIMEOUT
        while ident not in self.answers and sid not in self.gone:  # a session that detached answers no more
            if time.monotonic() > deadline:
                raise RuntimeError(f'{method}: no answer in {TIMEOUT} s')
            self.receive(deadline - time.monotonic())
        answer = self.answers.pop(ident, {'error': {'message': CLOSED}})
        if 'error' in answer:
            raise RuntimeError(f"{method}: {answer['error'].get('message')}")
        return answer.get('result', {})

    def receive(self, timeout):
        """One message: an answer by its id, or an event. A paused request to a path of STATE_PATHS fails before it
        leaves the browser, any other paused request goes on; a page, frame or worker that attaches gets the guard."""
        text = self.socket.recv(timeout)
        if text is None:
            return
        message = json.loads(text)
        if 'id' in message:
            self.answers[message['id']] = message
            return
        self.events.append(message)
        p, sid, method = message.get('params', {}), message.get('sessionId'), message.get('method')
        if method == 'Fetch.requestPaused' and self.refuse(p['request']['url']):
            self.blocked.add(p.get('networkId'))
            self.send('Fetch.failRequest', sid, requestId=p['requestId'], errorReason='BlockedByClient')
        elif method == 'Fetch.requestPaused':
            self.send('Fetch.continueRequest', sid, requestId=p['requestId'])
        elif method == 'Target.attachedToTarget':
            try:
                self.block(p['sessionId'], p['targetInfo']['type'], p['waitingForDebugger'])
            except RuntimeError as error:  # a frame or worker that closed before it ran needs no guard
                if not str(error).endswith(CLOSED):
                    raise
        elif method == 'Target.detachedFromTarget':
            self.gone.add(p['sessionId'])

    def block(self, sid, kind, waiting=True):
        """The WebSocket guard and the network events in the session `sid` and each frame and worker it starts. The
        calls go out at once, the guard first: a worker answers only when it runs, a new frame waits for the debugger
        until its answers are read. Each answer is read also after a detach, so a refusal or a failed guard counts.
        A sandboxed srcdoc frame does not wait: it gets the guard in its document too, late for a WebSocket at once."""
        frame = kind in ('page', 'iframe')
        calls = [('Page.enable', {}), ('Page.addScriptToEvaluateOnNewDocument', {'source': self.guard})]
        calls = calls if frame else []
        if not (frame and waiting):
            calls.append(('Runtime.evaluate', {'expression': self.guard}))
        calls += [('Network.enable', {}), ('Target.setAutoAttach', AUTO_ATTACH)]
        calls += [('Runtime.runIfWaitingForDebugger', {})] if waiting and not frame else []
        closed = None
        for ident, method in [(self.send(method, sid, **params), method) for method, params in calls]:
            try:
                if 'exceptionDetails' in self.answer(ident, method, sid):
                    raise RuntimeError(f'the WebSocket guard of a {kind} failed')
            except RuntimeError as error:
                if not str(error).endswith(CLOSED):
                    raise
                closed = error
        if closed:
            raise closed
        if waiting and frame:
            self.call('Runtime.runIfWaitingForDebugger', sid)

    def wait(self, seconds):
        """Keep each event of the next `seconds`."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.receive(end - time.monotonic())


def admin_login():
    """(user, key) of the store that the verifier names. Exit 2 when the verifier or the store cannot give it."""
    key_store = servr_module('key_store')
    login_lib = key_store.login_lib
    base = os.environ.get('XDG_CONFIG_HOME', '')
    path = (Path(base) if os.path.isabs(base) else Path.home() / '.config') / measure.STATE_NAME / login_lib.VERIFIER
    data = login_lib.read_verifier(path)
    if data is None:
        raise Refused(2, f'no valid verifier file: {path}')
    if 'pending' in data:
        raise Refused(2, 'a rotate of the admin key did not finish; servr login status names the two stores')
    item = data['store']
    if item.get('kind') not in key_store.STORE:
        raise Refused(2, f'the verifier names an unknown store: {item.get("kind")}')
    try:
        key = key_store.STORE[item['kind']][3](item)
    except key_store.StoreError as error:
        raise Refused(2, f'cannot read the admin key from {key_store.describe(item)}: {error}') from None
    if not key:
        raise Refused(2, f'cannot read the admin key from {key_store.describe(item)}')
    return data['user'], key


def session_cookie(host, port, origin, user, key):
    """One POST /login with the form of the login page. The cookie of the answer, as DevTools Network.setCookie
    takes it. Exit 3 for any answer but 303 with a cookie: one try only, so the login throttle never counts more."""
    body = urlencode({'user': user, 'key': key, 'next': '/chat'})
    connection = http.client.HTTPConnection(host, port, timeout=30)
    try:
        connection.request('POST', '/login', body=body, headers={
            'Host': urlsplit(origin).netloc, 'Origin': origin, 'Content-Type': 'application/x-www-form-urlencoded'})
        answer = connection.getresponse()
        answer.read()
    finally:
        connection.close()
    cookie = answer.getheader('Set-Cookie') or ''
    pair, *attributes = [part.strip() for part in cookie.split(';')]
    name, sep, value = pair.partition('=')
    if answer.status != 303 or not sep or not value:
        raise Refused(3, f'POST /login answered {answer.status}' + ('' if value else ' with no session cookie'))
    flags = {}
    for attribute in attributes:
        k, _, v = attribute.partition('=')
        flags[k.strip().lower()] = v.strip()
    same_site = flags.get('samesite', 'lax').capitalize()
    return {'name': name, 'value': value, 'url': origin + '/', 'path': flags.get('path') or '/',
            'httpOnly': 'httponly' in flags, 'secure': 'secure' in flags,
            'sameSite': same_site if same_site in ('Strict', 'Lax', 'None') else 'Lax'}


def view(browser, sid, origin, url, window):
    """One view of `url` in the tab `sid`: from the navigation to the load event and `window` seconds more."""
    browser.wait(0.5)
    browser.events.clear()
    browser.call('Page.navigate', sid, url=url)
    deadline = time.monotonic() + TIMEOUT
    loaded = lambda: any(e.get('method') == 'Page.loadEventFired' and e.get('sessionId') == sid
                         for e in browser.events)
    while not loaded():
        if time.monotonic() > deadline:
            raise Refused(3, f'{url}: no load event in {TIMEOUT} s')
        browser.wait(0.2)
    browser.wait(window)
    page = json.loads(browser.call('Runtime.evaluate', sid, expression=READ, returnByValue=True)['result']['value'])
    requests, finished, failed, statuses, methods = {}, {}, {}, {}, set()
    sockets, start = {}, None
    for event in browser.events:
        if event.get('sessionId') != sid:
            continue
        p, method = event.get('params', {}), event.get('method')
        if method == 'Network.requestWillBeSent' and p['request']['url'].startswith('http'):
            requests[p['requestId']] = (p['request']['method'], p['request']['url'])
            methods.add(p['request']['method'])
            if start is None and p.get('type') == 'Document':
                start = p['timestamp']
        elif method == 'Network.responseReceived':
            statuses[p['requestId']] = p['response']['status']
        elif method == 'Network.loadingFinished':
            finished[p['requestId']] = p.get('encodedDataLength', 0)
        elif method == 'Network.loadingFailed':
            failed[p['requestId']] = p.get('blockedReason') or p.get('errorText')
        elif method == 'Network.webSocketCreated':
            sockets[p['requestId']] = {'path': urlsplit(p['url']).path, 'status': None, 'handshake': None,
                                       'first_frame': None, 'frames': 0, 'error': None}
        elif method == 'Network.webSocketHandshakeResponseReceived' and p['requestId'] in sockets:
            sockets[p['requestId']].update(status=p['response']['status'], handshake=p['timestamp'])
        elif method == 'Network.webSocketFrameReceived' and p['requestId'] in sockets:
            entry = sockets[p['requestId']]
            entry['frames'] += 1
            entry['first_frame'] = entry['first_frame'] or p['timestamp']
        elif method == 'Network.webSocketFrameError' and p['requestId'] in sockets:
            sockets[p['requestId']]['error'] = p.get('errorMessage')
    # Each session counts here: the page and each frame or worker that it started. A request is blocked only when the
    # Fetch block failed it; a request that failed after the answer of the server (CORS) reached the server.
    reached = set()
    for event in browser.events:
        p, method = event.get('params', {}), event.get('method')
        if method == 'Network.webSocketCreated' or (
                method == 'Network.requestWillBeSent' and p['requestId'] not in browser.blocked):
            reached.add(p.get('url') or p['request']['url'])
    reached = sorted({folded(address) for address in reached if browser.refuse(address)})
    if reached:
        raise Refused(3, f'{url}: the view reached a blocked path: {" ".join(reached)}')
    since = lambda stamp: None if stamp is None or start is None else round((stamp - start) * 1000)
    for entry in sockets.values():
        entry['handshake_ms'], entry['first_frame_ms'] = since(entry.pop('handshake')), since(entry.pop('first_frame'))
    files = sorted(({'path': url[len(origin):] if url.startswith(origin) else url, 'method': method,
                     'status': statuses.get(rid), 'bytes': finished.get(rid, 0), 'failed': failed.get(rid)}
                    for rid, (method, url) in requests.items()), key=lambda f: f['path'])
    marks = page['m']
    stop = (page['nav'] or {}).get('load', 0) + window * 1000
    tbt = 0.0
    for begin, duration in marks['lt']:
        a, b = max(begin, marks['fcp']), min(begin + duration, stop)
        if b - a > 50:
            tbt += b - a - 50
    return {'status': (page['nav'] or {}).get('status'), 'path': page['path'], 'requests': len(requests),
            'bytes': sum(f['bytes'] for f in files), 'methods': sorted(methods),
            'answers_304': sum(1 for f in files if f['status'] == 304), 'lcp': round(marks['lcp']),
            'fcp': round(marks['fcp']), 'tbt': round(tbt), 'long_tasks': len(marks['lt']),
            'elements': page['elements'], 'visibility': page['vis'], 'nav': page['nav'],
            'sockets': list(sockets.values()), 'failed': [f for f in files if f['failed']], 'files': files}


def run(browser, origin, path, cookie, window):
    """One run of `path` in a new browser context: the first view and the repeat view."""
    context = browser.call('Target.createBrowserContext', disposeOnDetach=True)['browserContextId']
    target = browser.call('Target.createTarget', url='about:blank', browserContextId=context)['targetId']
    try:
        sid = browser.call('Target.attachToTarget', targetId=target, flatten=True)['sessionId']
        browser.call('Emulation.setDeviceMetricsOverride', sid, **VIEW)
        browser.call('Emulation.setTouchEmulationEnabled', sid, enabled=True, maxTouchPoints=TOUCH_POINTS)
        browser.call('Emulation.setUserAgentOverride', sid, userAgent=UA, platform=PLATFORM)
        # A browser window in the background paints only with focus emulation.
        browser.call('Emulation.setFocusEmulationEnabled', sid, enabled=True)
        browser.call('Emulation.setCPUThrottlingRate', sid, rate=CPU)
        browser.call('Network.emulateNetworkConditions', sid, offline=False, latency=LATENCY_MS,
                     downloadThroughput=DOWN_BPS, uploadThroughput=UP_BPS)
        browser.call('Network.setCacheDisabled', sid, cacheDisabled=False)
        if browser.call('Network.setCookie', sid, **cookie).get('success') is False:
            raise Refused(3, 'the browser did not take the session cookie')
        browser.call('Page.addScriptToEvaluateOnNewDocument', sid, source=OBSERVERS)
        # The answers of the first navigation of a new context were not stored in the cache; one data: page first.
        browser.call('Page.navigate', sid, url='data:text/html,<p>start</p>')
        browser.wait(1.0)
        first = view(browser, sid, origin, origin + path, window)
        if first['status'] != 200 or first['path'] != path:
            raise Refused(3, f'{path} answered {first["status"]} at {first["path"]}; check the session')
        return {'first': first, 'repeat': view(browser, sid, origin, origin + path, window)}
    finally:
        browser.call('Target.closeTarget', targetId=target)
        browser.call('Target.disposeBrowserContext', browserContextId=context)


def median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values)) if values else None


def summary(path, runs):
    firsts = [r['first'] for r in runs]
    row = {'page': path, **{k: median([f[k] for f in firsts])
                            for k in ('lcp', 'tbt', 'fcp', 'requests', 'bytes', 'elements')}}
    sockets = {}
    for first in firsts:
        for entry in first['sockets']:
            sockets.setdefault(entry['path'], []).append(entry)
    row['sockets'] = [{'path': p, 'statuses': sorted({e['status'] for e in entries}, key=str),
                       'per_view': len(entries) / len(firsts),
                       'first_frame_ms': median([e['first_frame_ms'] for e in entries])}
                      for p, entries in sockets.items()]
    return row


def table(report):
    lines = [f"Servr phone profile: {report['origin']}, {report['time']}, {report['browser']}, "
             f"median of {report['runs']} first views",
             f"{'page':24}  {'LCP ms':>7}  {'TBT ms':>7}  {'FCP ms':>7}  {'req':>4}  {'bytes':>9}  {'elements':>8}  "
             'sockets: status, first frame ms']
    for row in report['pages']:
        sockets = '; '.join(f"{s['path']} {'/'.join(map(str, s['statuses']))}, {s['first_frame_ms']}"
                            for s in row['sockets']) or '-'
        cells = [row[k] for k in ('lcp', 'tbt', 'fcp', 'requests', 'bytes', 'elements')]
        lines.append(f"{row['page']:24}  {cells[0]!s:>7}  {cells[1]!s:>7}  {cells[2]!s:>7}  {cells[3]!s:>4}  "
                     f"{cells[4]!s:>9}  {cells[5]!s:>8}  {sockets}")
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('--cdp', required=True, help='host:port of the DevTools endpoint, a loopback address')
    parser.add_argument('--host', default='127.0.0.1', help='the Servr address: 127.0.0.1, ::1 or localhost')
    parser.add_argument('--port', type=int, default=6790)
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--window', type=float, default=5.0, help='seconds after the load event (default 5)')
    parser.add_argument('--json', action='store_true', help='print each view as JSON')
    parser.add_argument('pages', nargs='+', help='page paths, for example /chat /chat/t/t1a2')
    args = parser.parse_args(argv)
    try:
        cdp_host, _, cdp_port = args.cdp.rpartition(':')
        if cdp_host not in map(bracket, measure.LOOPBACK) or not (
                cdp_port.isascii() and cdp_port.isdigit() and 1 <= int(cdp_port) <= 65535):
            raise Refused(2, f'not a loopback DevTools address with a port 1 to 65535: {args.cdp}')
        if args.host not in measure.LOOPBACK or not 1 <= args.port <= 65535 or args.runs < 1 or args.window < 0:
            raise Refused(2, 'the host must be a loopback address, the port 1 to 65535, --runs at least 1')
        pages = {page for page in measure.PAGES if '{' not in page}
        refused = [page for page in args.pages
                   if not measure.allowed(page) or not (page in pages or measure.THREAD.fullmatch(page))]
        if refused:
            raise Refused(2, f'not a page of the allow-list: {" ".join(refused)}')
        origin = f'http://{bracket(args.host)}:{args.port}'
        browser = Browser(cdp_host.strip('[]'), int(cdp_port))
        try:
            user, key = admin_login()
            cookie = session_cookie(args.host, args.port, origin, user, key)
            del key
            raw = {page: [run(browser, origin, page, cookie, args.window) for _ in range(args.runs)]
                   for page in args.pages}
            del cookie
        finally:
            browser.socket.close()
    except Refused as refusal:
        print(f'servr_phone: {refusal}', file=sys.stderr)
        return refusal.code
    except (OSError, http.client.HTTPException, RuntimeError, ValueError, KeyError) as error:
        # OSError: a socket or a time limit; the others: a DevTools answer that is not what the run needs.
        print(f'servr_phone: {type(error).__name__}: {error}', file=sys.stderr)
        return 3
    report = {'origin': origin, 'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'browser': browser.version.get('Browser'), 'runs': args.runs, 'window': args.window,
              'pages': [summary(page, runs) for page, runs in raw.items()]}
    if args.json:
        report['views'] = raw
    print(json.dumps(report, indent=1) if args.json else table(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Measure the first view of each Servr page: requests, bytes, elements and time to first byte. Read-only.

Usage: servr_measure.py [--port 6790] [--host 127.0.0.1] [--token-file <path>] [--thread <address>]
                        [--runs 3] [--json]

For each page of PAGES the script GETs the HTML `--runs` times. Run 1 gives the cold time to first byte and the
HTML that it reads; the median of the other runs gives the warm time. Then it GETs, one time each, the files that
the page loads at once: each `src` or `href` of a `<script>`, `<link>` or `<img>` tag, and the static imports of
each script and the `@import` lines of each style sheet, followed to the end. A dynamic `import()` loads later and
is listed as lazy, not fetched.

Safety:

- The script sends GET only. Each request goes through `allowed()`: a page of PAGES, a thread page, a file below
  /static/ or a Chatr file of CHAT_FILES. Any other path is listed as skipped and never sent. A path of STATE_PATHS
  changes state (a GET of /walkr starts walkr-compare, /logout ends the session), so `allowed()` refuses it also
  when a later pattern would take it. The phone profiler of the full edition, when present, blocks the same paths in the browser.
- The host is a loopback address only. The CLI token goes from its file into the header TOKEN_HEADER and is never
  printed. A page or a file of a page that does not answer 200 stops the run with exit 3, with no redirect followed:
  a missing file would lower the byte counts, and a later run could take that for a gain.

Columns: `wire` is the bytes received on the socket (status line, headers and body as sent, also when compressed);
`body` is the sum of the bodies as sent; html, js, css and other split `body` by content type; `gzip-9` is the sum
of each decoded body after gzip level 9 (computed); `elements` counts the start tags of the HTML of run 1.
Exit 2 is a refusal of the arguments or of the token file.
"""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import socket
import statistics
import sys
import time
from urllib.parse import urljoin, urlsplit
import zlib

# The same names as login.py (CLI_TOKEN_FILE, TOKEN_HEADER) and artifactr_store.state_dir(). The script also runs
# from a copy outside the kit, so it does not import them.
TOKEN_HEADER = 'X-Tenant-Servr-Token'
TOKEN_FILE = 'cli-token'
STATE_NAME = 'tenant-servr'
LOOPBACK = ('127.0.0.1', '::1', 'localhost')
# The fixed allow-list. The thread page needs an address: --thread, or the first thread link of the /chat HTML.
PAGES = ('/chat', '/chat/t/{thread}', '/travelr', '/artifactr', '/configuratr')
THREAD = re.compile(r'/chat/t/[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?')
STATIC = re.compile(r'/static/[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*')
APP_ASSET = re.compile(r'/_app/[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*')
CHAT_FILES = frozenset(('/chat/manifest.webmanifest', '/chat/host.css', '/chat/icon.svg', '/chat/icon-192.png',
                        '/chat/icon-512.png'))
NEVER = re.compile(r'/(?:walkr|_walkr|logout|login|api)(?:[/?#]|$)')
# The paths whose request changes state, and each path below them: a GET of /walkr starts walkr-compare, /logout ends
# the session, /memory starts the memory child, the others are write routes of Artifactr, Configuratr and the push
# control. allowed() refuses each one, and the phone profiler of the full edition, when present, blocks each one in the browser.
STATE_PATHS = ('/walkr', '/_walkr/', '/logout', '/memory', '/api/archive/', '/api/restore/', '/api/delete/', '/api/seen/',
               '/api/configuratr/', '/chat/push/subscribe', '/chat/push/unsubscribe', '/chat/push/held')
TIMEOUT = 60
# The encodings of a browser. The script decodes gzip and deflate always, br and zstd when the module is there.
ACCEPT_ENCODING = 'gzip, deflate, br, zstd'
TAG = re.compile(r'<(?:script|link|img)\b[^>]*>', re.I)
ATTR = re.compile(r'\b(?:src|href)\s*=\s*["\']([^"\']+)["\']', re.I)
IMPORT_FROM = re.compile(r'\bfrom\s*["\']([^"\']+)["\']')
IMPORT_BARE = re.compile(r'(?:^|[;\n])\s*import\s*["\']([^"\']+)["\']')
IMPORT_LAZY = re.compile(r'\bimport\s*\(\s*["\']([^"\']+)["\']\s*\)')
CSS_IMPORT = re.compile(r'@import\s+(?:url\(\s*)?["\']?([^"\')\s;]+)', re.I)
THREAD_LINK = re.compile(r'href="(/chat/t/[^"?#]+)"')
START_TAG = re.compile(rb'<[a-zA-Z]')


class Refused(Exception):
    """A refusal with its exit code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def allowed(path):
    """True for a path of the allow-list: a page, a thread page, a /static/ file or a Chatr file. Never NEVER."""
    if path.startswith(STATE_PATHS) or NEVER.search(path) or '/../' in path or path.endswith('/..'):
        return False
    pages = {page for page in PAGES if '{' not in page}
    return (path in pages or path in CHAT_FILES or bool(THREAD.fullmatch(path))
            or bool(STATIC.fullmatch(path)) or bool(APP_ASSET.fullmatch(path)))


def token_path(named):
    if named:
        return Path(named).expanduser()
    base = os.environ.get('XDG_STATE_HOME', '')
    base = Path(base) if os.path.isabs(base) else Path.home() / '.local/state'
    return base / STATE_NAME / TOKEN_FILE


def read_token(path):
    try:
        token = path.read_text(encoding='ascii').strip()
    except (OSError, ValueError) as error:
        raise Refused(2, f'no CLI token: {path}: {type(error).__name__}') from None
    if not token:
        raise Refused(2, f'no CLI token: {path} is empty')
    # The token goes into a raw request line: a space or a control character could end the header there.
    if any(ord(char) <= 0x20 or ord(char) >= 0x7f for char in token):
        raise Refused(2, f'no CLI token: {path} holds a space or a control character')
    return token


def decode(body, encoding):
    """The decoded body, or None when no module here decodes `encoding`."""
    encoding = encoding.strip().lower()
    if encoding in ('', 'identity'):
        return body
    if encoding == 'gzip':
        return gzip.decompress(body)
    if encoding == 'deflate':
        try:
            return zlib.decompress(body)
        except zlib.error:
            return zlib.decompress(body, -zlib.MAX_WBITS)
    try:
        if encoding == 'br':
            import brotli
            return brotli.decompress(body)
        if encoding == 'zstd':
            from compression import zstd
            return zstd.decompress(body)
    except ImportError:
        return None
    return None


def dechunk(data):
    out, at = bytearray(), 0
    while True:
        end = data.index(b'\r\n', at)
        size = int(data[at:end].split(b';', 1)[0], 16)
        if size == 0:
            return bytes(out)
        out += data[end + 2:end + 2 + size]
        at = end + 2 + size + 2


def get(host, port, token, path):
    """One GET of `path` on a new connection. The time to first byte counts from the connect, as curl's
    time_starttransfer does."""
    if not allowed(path):
        raise Refused(2, f'not on the allow-list: {path}')
    name = f'[{host}]' if ':' in host else host
    request = (f'GET {path} HTTP/1.1\r\nHost: {name}:{port}\r\nAccept: */*\r\nAccept-Encoding: {ACCEPT_ENCODING}\r\n'
               f'{TOKEN_HEADER}: {token}\r\nConnection: close\r\n\r\n').encode('ascii')
    start = time.perf_counter()
    first = None
    data = bytearray()
    with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
        sock.sendall(request)
        head_end = length = None
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            if first is None:
                first = time.perf_counter()
            data += chunk
            if head_end is None and b'\r\n\r\n' in data:
                head_end = data.index(b'\r\n\r\n') + 4
                match = re.search(rb'(?im)^content-length:\s*(\d+)\s*$', bytes(data[:head_end]))
                length = int(match.group(1)) if match else None
            if head_end is not None and length is not None and len(data) >= head_end + length:
                break
    end = time.perf_counter()
    if head_end is None:
        raise Refused(3, f'{path}: no complete answer header')
    head = bytes(data[:head_end]).decode('latin-1')
    lines = head.split('\r\n')
    status = int(lines[0].split()[1])
    headers = {}
    for line in lines[1:]:
        key, sep, value = line.partition(':')
        if sep:
            headers[key.strip().lower()] = value.strip()
    sent = bytes(data[head_end:])
    if length is not None:
        sent = sent[:length]
    if 'chunked' in headers.get('transfer-encoding', '').lower():
        sent = dechunk(sent)
    return {'path': path, 'status': status, 'type': headers.get('content-type', '').split(';')[0].strip(),
            'encoding': headers.get('content-encoding', ''), 'wire': len(data), 'body': len(sent),
            'decoded': decode(sent, headers.get('content-encoding', '')),
            'ttfb': round((first or end) - start, 4), 'total': round(end - start, 4)}


def kind(answer):
    content = answer['type']
    if content == 'text/html':
        return 'html'
    if 'javascript' in content:
        return 'js'
    if content == 'text/css':
        return 'css'
    return 'other'


def refs(base, text, html):
    """The paths that `text` loads at once, and the lazy ones. Same-origin paths only."""
    eager, lazy = [], []
    if html:
        for tag in TAG.findall(text):
            eager += ATTR.findall(tag)
    elif base.endswith('.css'):
        eager += CSS_IMPORT.findall(text)
    else:
        eager += IMPORT_FROM.findall(text) + IMPORT_BARE.findall(text)
        lazy += IMPORT_LAZY.findall(text)
    def local(values):
        out = []
        for value in values:
            if value.startswith(('/', './', '../')) and not value.startswith('//'):
                path = urlsplit(urljoin(base, value)).path
                if path not in out:
                    out.append(path)
        return out
    return local(eager), local(lazy)


def page(host, port, token, path, runs):
    """The measure of one page: its HTML `runs` times, then each file that it loads at once."""
    html = [get(host, port, token, path) for _ in range(runs)]
    for answer in html:
        if answer['status'] != 200:
            raise Refused(3, f'{path} answered {answer["status"]}; check the token and the port')
    first = html[0]
    text = (first['decoded'] or b'').decode('utf-8', 'replace')
    files, skipped, lazy, queue, seen = [], [], [], [], {path}
    pending, more = refs(path, text, True)
    queue += pending
    lazy += more
    while queue:
        target = queue.pop(0)
        if target in seen:
            continue
        seen.add(target)
        if not allowed(target):
            skipped.append(target)
            continue
        answer = get(host, port, token, target)
        if answer['status'] != 200:
            raise Refused(3, f'{target} of {path} answered {answer["status"]}; the numbers of a page with a missing '
                             'file are not a baseline')
        files.append(answer)
        if answer['decoded'] is not None and kind(answer) in ('js', 'css'):
            pending, more = refs(target, answer['decoded'].decode('utf-8', 'replace'), False)
            queue += [p for p in pending if p not in seen]
            lazy += [p for p in more if p not in lazy]
    answers = [first] + files
    by_kind = {'html': 0, 'js': 0, 'css': 0, 'other': 0}
    for answer in answers:
        by_kind[kind(answer)] += answer['body']
    gzip9 = sum(len(gzip.compress(a['decoded'], 9)) for a in answers if a['decoded'] is not None)
    warm = [a['ttfb'] for a in html[1:]]
    return {
        'page': path, 'requests': len(answers), 'wire': sum(a['wire'] for a in answers),
        'body': sum(a['body'] for a in answers), **by_kind, 'gzip9': gzip9,
        'elements': len(START_TAG.findall(first['decoded'] or b'')),
        'ttfb_cold': first['ttfb'], 'ttfb_warm': round(statistics.median(warm), 4) if warm else None,
        'ttfb_runs': [a['ttfb'] for a in html],
        'files': [{k: a[k] for k in ('path', 'status', 'type', 'encoding', 'wire', 'body', 'ttfb')} for a in files],
        'not_decoded': [a['path'] for a in answers if a['decoded'] is None],
        'skipped': skipped, 'lazy': lazy, 'html_text': text,
    }


def thread_of(chat_html):
    """The first thread link of the /chat HTML: a local address first, else a remote one."""
    links = [link for link in THREAD_LINK.findall(chat_html) if THREAD.fullmatch(link)]
    local = [link for link in links if link.count('/') == 3]
    return (local or links or [None])[0]


def measure(host, port, token, thread, runs):
    results, notes = [], []
    for pattern in PAGES:
        if '{thread}' in pattern:
            path = '/chat/t/' + thread if thread else None
            if path is None:
                notes.append('thread page skipped: no thread link in /chat and no --thread')
                continue
        else:
            path = pattern
        result = page(host, port, token, path, runs)
        if path == '/chat' and not thread:
            found = thread_of(result['html_text'])
            thread = found[len('/chat/t/'):] if found else None
        result.pop('html_text')
        results.append(result)
    return results, notes


COLUMNS = (('page', 'page', 24), ('requests', 'req', 4), ('wire', 'wire B', 9), ('body', 'body B', 9),
           ('html', 'html B', 8), ('js', 'js B', 8), ('css', 'css B', 8), ('other', 'other B', 8),
           ('gzip9', 'gzip-9 B', 9), ('elements', 'elements', 8), ('ttfb_cold', 'cold s', 7),
           ('ttfb_warm', 'warm s', 7))


def table(report):
    lines = [f"Servr first view: {report['origin']}, {report['time']}, {report['runs']} runs of each HTML "
             '(run 1 cold, warm = median of the others)',
             '  '.join(title.rjust(width) if key != 'page' else title.ljust(width) for key, title, width in COLUMNS)]
    for row in report['pages']:
        cells = []
        for key, _, width in COLUMNS:
            value = row[key]
            text = '-' if value is None else (f'{value:.3f}' if isinstance(value, float) else str(value))
            cells.append(text.ljust(width) if key == 'page' else text.rjust(width))
        lines.append('  '.join(cells))
    for row in report['pages']:
        if row['skipped'] or row['lazy'] or row['not_decoded']:
            lines.append(f"{row['page']}: skipped {row['skipped'] or '-'}; lazy {row['lazy'] or '-'}; "
                         f"not decoded {row['not_decoded'] or '-'}")
    lines += report['notes']
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('--host', default='127.0.0.1', help='a loopback address: 127.0.0.1, ::1 or localhost')
    parser.add_argument('--port', type=int, default=6790)
    parser.add_argument('--token-file', help='default: $XDG_STATE_HOME or ~/.local/state, then tenant-servr/cli-token')
    parser.add_argument('--thread', help='the address of the thread page, for example t1a2')
    parser.add_argument('--runs', type=int, default=3, help='GETs of each HTML; run 1 is cold (default 3)')
    parser.add_argument('--json', action='store_true', help='print the full report as JSON')
    args = parser.parse_args(argv)
    try:
        if args.host not in LOOPBACK:
            raise Refused(2, f'not a loopback host: {args.host}')
        if not 1 <= args.port <= 65535 or args.runs < 2:
            raise Refused(2, 'the port must be 1 to 65535 and --runs at least 2')
        if args.thread and not allowed('/chat/t/' + args.thread):
            raise Refused(2, f'not a thread address: {args.thread}')
        token = read_token(token_path(args.token_file))
        pages, notes = measure(args.host, args.port, token, args.thread, args.runs)
    except Refused as refusal:
        print(f'servr_measure: {refusal}', file=sys.stderr)
        return refusal.code
    except (OSError, zlib.error, EOFError, ValueError, IndexError) as error:
        # OSError: the connection; the others: an answer that is not valid HTTP or not valid compressed data.
        print(f'servr_measure: {args.host}:{args.port}: {type(error).__name__}: {error}', file=sys.stderr)
        return 3
    name = f'[{args.host}]' if ':' in args.host else args.host
    report = {'origin': f'http://{name}:{args.port}', 'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'runs': args.runs, 'pages': pages, 'notes': notes}
    print(json.dumps(report, indent=1) if args.json else table(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""servr, the local tenant-servr server: a web server on 127.0.0.1 for the artifacts of the artifactr store.

`servr start` runs this file: `python3 -B servr_server.py --port N`. The root page links to the artifactr page, the
index of the artifacts (/artifactr), and to /walkr, which redirects to the Walkr Compare page on this origin. The server answers
GET and HEAD, the archive, restore and delete writes, the optional phone routes when present, and the requests that it
passes to Walkr and Memory. It admits only a loopback peer with a loopback name in the Host header, and runs a retention
sweep at its start and then once an hour. With the config key publicOrigin, a loopback peer with the host of
that origin in the Host header is a public request (a reverse proxy sends it through an SSH forward): it reaches the
pages of `public_route`, and never /healthz, /api/login or /events/v2. With only the old key walkrPublicOrigin, a
public request reaches only GET /walkr and the pass list of the Walkr page, as before. Each local request but /login,
/logout, /healthz, /static/ and /events/v2 needs a session of the admin login or the local CLI token
(`login_refusal`, login.py). A public request needs a session for each page but /login, /logout, /static/, GET /walkr
and the pass list of the Walkr page, and the CLI token is not valid for it. With the config keys tailnetServeHost
and tailnetOwnerLogin, a request on the Unix socket serve.sock with the serve host of `tailscale serve` in
X-Forwarded-Host and the owner login in Tailscale-User-Login reaches the Chatr pages with no cookie (tailnet_admission);
each other request of that host is refused. With publicOrigin and the config key publicAuthentikUsers, one
X-Authentik-Username header with an allowed name counts as the login of a public request on the TCP port whose client
socket is of the user of this server (proxy_login); the serve socket never reads that header. It runs until
`servr off`. Python 3 standard library only.

To add a screen, add one entry to ROUTES. To add a content type, add one entry to VIEWS (and to the upload types of
the CLI).
"""
import argparse
import base64
import collections
import faulthandler
from functools import cache
import hashlib
import hmac
import html
import http.server
import ipaddress
import json
import os
from pathlib import Path
import posixpath
import re
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
import unicodedata
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
import zlib

import app_build
import artifactr_store as store_lib
import band_counts
import configuratr_page
import configuratr_snapshot
import configuratr_skills
import configuratr_write
import walkr_front
import events
import local_sockets
import login as login_lib
import memory_front
import travelr_page

try:
    import phone_routes
except ImportError:
    phone_routes = None

if phone_routes is not None:
    phone_routes.register(sys.modules[__name__])

WEB = Path(__file__).resolve().parent / 'web'
SWEEP_SECONDS = 3600
# /api/state answers from the last read of the store while it is younger than this, so many open pages cost one read.
STATE_SECONDS = 2
LOOPBACK_NAMES = ('127.0.0.1', 'localhost', '[::1]')
# The policy of each artifact answer: no allow-same-origin, so a stored page gets an opaque origin and cannot act
# as the server origin. The frame of the viewer page has the same tokens.
SANDBOX = 'allow-scripts allow-popups allow-forms allow-modals allow-downloads'
# The policy of the pages of the server origin (the index and the viewer): the poll of /api/state goes to this
# origin only.
PAGE_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; frame-src 'self'; connect-src 'self'; "
               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
INDEX_POLICY = PAGE_POLICY + "; img-src 'self'"
# The login page has its own policy: its form posts to this origin. Each other page keeps form-action 'none'.
LOGIN_POLICY = PAGE_POLICY.replace("form-action 'none'", "form-action 'self'")
COMMON_HEADERS = {'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
                  'Cache-Control': 'no-store'}
# Memory uses the clipboard for Copy. Chatr notifications and push have their own permission prompts.
HTML_HEADERS = {
    'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
    'Permissions-Policy': (
        'accelerometer=(), autoplay=(), camera=(), clipboard-read=(), clipboard-write=(self), '
        'display-capture=(), encrypted-media=(), fullscreen=(), gamepad=(), geolocation=(), gyroscope=(), '
        'hid=(), idle-detection=(), local-fonts=(), magnetometer=(), microphone=(), midi=(), payment=(), '
        'picture-in-picture=(), publickey-credentials-create=(), publickey-credentials-get=(), '
        'screen-wake-lock=(), serial=(), usb=(), window-management=(), xr-spatial-tracking=()'),
}
# The static files: URL name -> content type. The server reads no other file of its web directory.
STATIC = {
    'theme.css': 'text/css; charset=utf-8',
    'theme.js': 'text/javascript; charset=utf-8',
    'index.css': 'text/css; charset=utf-8',
    'login.js': 'text/javascript; charset=utf-8',
    'archive.js': 'text/javascript; charset=utf-8',
    'band-counts.js': 'text/javascript; charset=utf-8',
    'session-guard.js': 'text/javascript; charset=utf-8',
    'noscript.css': 'text/css; charset=utf-8',
    'index.js': 'text/javascript; charset=utf-8',
    'live.js': 'text/javascript; charset=utf-8',
    'viewer.js': 'text/javascript; charset=utf-8',
    'markdown.css': 'text/css; charset=utf-8',
    'markdown.js': 'text/javascript; charset=utf-8',
    'travelr.css': 'text/css; charset=utf-8',
    'a2ui.js': 'text/javascript; charset=utf-8',
    'chat-markdown.js': 'text/javascript; charset=utf-8',
    'configuratr.css': 'text/css; charset=utf-8',
    'configuratr-look.css': 'text/css; charset=utf-8',
    'configuratr.js': 'text/javascript; charset=utf-8',
    'vendor/marked.umd.js': 'text/javascript; charset=utf-8',
    'vendor/highlight.min.js': 'text/javascript; charset=utf-8',
}
if phone_routes is not None:
    STATIC.update(phone_routes.STATIC)


# Minimum raw body size for gzip compression, zlib levels (6 for dynamic answers, 9 once for cached static files),
# and non-text/* media types that are still text on the wire.
GZIP_MIN_BYTES = 1024
GZIP_LEVEL = 6
STATIC_GZIP_LEVEL = 9
COMPRESSIBLE_TYPES = frozenset(('application/json', 'application/javascript', 'application/manifest+json',
                                'image/svg+xml'))
# Static ES module imports (import ... from "...", export ... from "...", bare import "..."), never dynamic import().
STATIC_IMPORT = re.compile(
    r'(?m)^[ \t]*(?:import|export)[ \t]+'
    r'(?:(?:[\w$*]+(?:\s+as\s+[\w$]+)?|\{[^}]*\})'
    r'(?:\s*,\s*(?:[\w$*]+(?:\s+as\s+[\w$]+)?|\{[^}]*\}))*\s+from\s+)?'
    r'["\']([^"\']+)["\']'
)
MODULE_SCRIPT = re.compile(r'<script\s+type="module"\s+src="/static/([^"]+)"\s*></script>')
# The limits of Handler.discard_body: the request body that servr reads and drops after a refusal.
DISCARD_BYTES = 1 << 20
DISCARD_SECONDS = 2.0


class Answer:
    def __init__(self, status, body=b'', content_type='text/plain; charset=utf-8', headers=None, gzip_body=None):
        self.status, self.body, self.content_type, self.headers = status, body, content_type, headers or {}
        self.gzip_body = gzip_body


def compressible_type(content_type):
    """True for text media types that gzip compresses well (excludes event streams and binary images)."""
    media = (content_type or '').partition(';')[0].strip().lower()
    if media == 'text/event-stream':
        return False
    return media.startswith('text/') or media in COMPRESSIBLE_TYPES or media.endswith(('+json', '+xml'))


def gzip_bytes(data, level=GZIP_LEVEL):
    """Compress `data` as an RFC 1952 gzip stream with zlib."""
    compressor = zlib.compressobj(level, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    return compressor.compress(data) + compressor.flush()


def accepts_gzip(headers):
    """True when the request's Accept-Encoding headers accept gzip (RFC 9110)."""
    gzip_q = None
    star_q = None
    for field in headers.get_all('Accept-Encoding') or ():
        for item in field.split(','):
            parts = [part.strip() for part in item.split(';')]
            coding = parts[0].lower()
            if not coding:
                continue
            q = 1.0
            for param in parts[1:]:
                name, sep, value = param.partition('=')
                if sep and name.strip().lower() == 'q':
                    try:
                        q = float(value.strip())
                    except ValueError:
                        q = 0.0
                    if not (0.0 <= q <= 1.0):
                        q = 0.0
            if coding in ('gzip', 'x-gzip'):
                gzip_q = q if gzip_q is None else max(gzip_q, q)
            elif coding == '*':
                star_q = q if star_q is None else max(star_q, q)
    if gzip_q is not None:
        return gzip_q > 0.0
    return star_q is not None and star_q > 0.0


def add_vary(headers, token):
    """Add `token` to the Vary header in `headers` without duplicating an existing entry."""
    key = next((name for name in headers if name.lower() == 'vary'), 'Vary')
    existing = [part.strip() for part in headers.get(key, '').split(',') if part.strip()]
    if token.lower() not in {part.lower() for part in existing}:
        existing.append(token)
    headers[key] = ', '.join(existing)


def encode_answer(answer, headers, request_headers):
    """Apply gzip compression and `Vary: Accept-Encoding` to any compressible answer of GZIP_MIN_BYTES or more.
    Returns the wire body bytes (compressed when the request accepts gzip and gzip shrinks the body, else raw)."""
    body = answer.body
    if (answer.status == 304 or len(body) < GZIP_MIN_BYTES or not compressible_type(answer.content_type)
            or any(name.lower() == 'content-encoding' for name in headers)):
        return body
    add_vary(headers, 'Accept-Encoding')
    if not accepts_gzip(request_headers):
        return body
    compressed = answer.gzip_body if answer.gzip_body is not None else gzip_bytes(body)
    if len(compressed) < len(body):
        headers['Content-Encoding'] = 'gzip'
        return compressed
    return body


def _direct_imports(web_dir, name):
    """Direct static `/static/` imports of JS file `name`, in source order."""
    try:
        source = (web_dir / name).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ()
    base_dir = posixpath.dirname('/static/' + name)
    out = []
    for spec in STATIC_IMPORT.findall(source):
        if spec.startswith('/static/'):
            target = posixpath.normpath(spec)
        elif spec.startswith(('./', '../')):
            target = posixpath.normpath(posixpath.join(base_dir, spec))
        else:
            continue
        if not target.startswith('/static/'):
            continue
        rel = target.removeprefix('/static/')
        if rel in STATIC and rel != name and rel not in out:
            out.append(rel)
    return tuple(out)


def build_module_graph(web_dir=WEB):
    """Map each JS file of STATIC to its transitive static imports in breadth-first order (excluding itself)."""
    direct = {name: _direct_imports(web_dir, name) for name in STATIC if name.endswith('.js')}
    graph = {}
    for entry in direct:
        seen = {entry}
        order = []
        queue = list(direct[entry])
        while queue:
            dep = queue.pop(0)
            if dep in seen:
                continue
            seen.add(dep)
            order.append(dep)
            queue.extend(direct.get(dep, ()))
        if order:
            graph[entry] = tuple(order)
    return graph


def with_modulepreloads(scripts, graph):
    """Insert `<link rel="modulepreload">` tags for each module script's static import graph in `scripts`."""
    if not scripts or not graph:
        return scripts
    seen = set()
    preloads = []
    for entry in MODULE_SCRIPT.findall(scripts):
        for dep in graph.get(entry, ()):
            if dep not in seen:
                seen.add(dep)
                preloads.append(f'<link rel="modulepreload" href="/static/{dep}">\n')
    if not preloads:
        return scripts
    tag = MODULE_SCRIPT.search(scripts)
    return scripts[:tag.start()] + ''.join(preloads) + scripts[tag.start():]


def page_scripts(handler, scripts):
    """Add `modulepreload` lines for the server's precomputed static import graph to `scripts`."""
    graph = getattr(handler.server, 'module_graph', None)
    if graph is None:
        graph = build_module_graph(WEB)
    return with_modulepreloads(scripts, graph)


def text(status, message):
    return Answer(status, (message + '\n').encode('utf-8'))


def log(message):
    print(time.strftime('%Y-%m-%dT%H:%M:%S') + ' ' + message, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# The views: content type -> (label of the index, renderer of the view, file extension of a download). A renderer
# gets the facts, the stored bytes and the theme of the request (one of THEMES, or None).
# ---------------------------------------------------------------------------
# The themes of the pages (web/theme.css): (value, label) in the order of the Theme list of Walkr, THEMES of
# packages/walkr/src/theme.js. The first one is the default. An artifact answer is sandboxed and has no storage, so the
# page that frames a Markdown view gives it the theme in the query `theme`.
THEME_CHOICES = (('torch-light', 'Torch Light'), ('torch-dark', 'Torch Dark'), ('lavender-light', 'Lavender Light'),
                 ('lavender-dark', 'Lavender Dark'), ('plum', 'Fleet / Plum Dusk'), ('night', 'Fleet / Soft Night'),
                 ('day', 'Fleet / Soft Day'), ('statue-light', 'Statue Light'), ('statue-dark', 'Statue Dark'),
                 ('light', 'Original Light'), ('dark', 'Original Dark'))
THEMES = tuple(value for value, _ in THEME_CHOICES)


def html_view(meta, source, theme):
    """An HTML artifact goes out as stored: it keeps its own colors."""
    return source


MARKDOWN_PAGE = """<!doctype html>
<html lang="en"{root}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="/static/theme.css">
<link rel="stylesheet" href="/static/markdown.css">
</head>
<body>
<main class="page">
<pre id="source" class="source">{source}</pre>
</main>
<script src="/static/vendor/marked.umd.js"></script>
<script src="/static/markdown.js"></script>
</body>
</html>
"""


def markdown_view(meta, source, theme):
    """A small page that holds the Markdown as inert text; the browser renders it with the vendored marked. `theme`
    is one of THEMES or None; with None the page shows Torch Light."""
    page = versioned_html(MARKDOWN_PAGE).format(
        root=f' data-theme="{theme}"' if theme else '',
        title=html.escape(str(meta.get('title') or 'Artifact')),
        source=html.escape(source.decode('utf-8', 'replace')))
    return page.encode('utf-8')


VIEWS = {
    'text/html': ('HTML', html_view, '.html'),
    'text/markdown': ('Markdown', markdown_view, '.md'),
}


# ---------------------------------------------------------------------------
# The routes: path pattern -> handler. A handler gets the request handler and the match.
# ---------------------------------------------------------------------------
def human_size(size):
    if size < 1024:
        return f'{size} B'
    if size < 1024 * 1024:
        return f'{size / 1024:.1f} KiB'
    return f'{size / (1024 * 1024):.1f} MiB'


def facts(meta):
    """The shown facts of one artifact as text; the callers escape each value."""
    slug = meta['slug']
    updated = meta.get('updatedAt') if store_lib.parse_time(meta.get('updatedAt')) else ''
    view = view_of(meta)
    # `tile` is the short type word of the static preview tile: the file extension of the type, for example MD.
    return {'slug': slug, 'label': view[0] if view else 'Other', 'tile': view[2][1:].upper() if view else 'FILE',
            'title': str(meta.get('title') or slug), 'file': str(meta.get('fileName') or ''),
            'repo': meta.get('repo') if isinstance(meta.get('repo'), str) else '',
            'created': meta['createdAt'], 'updated': updated, 'version': store_lib.version(meta)}


def time_tag(value):
    e = html.escape
    return f'<time datetime="{e(value)}">{e(value)}</time>'


def byte_size(meta):
    return meta.get('byteSize') if type(meta.get('byteSize')) is int else 0


def index_order(meta):
    """The sort key of the Updated column of the index: the time of the last change (`updatedAt` when it is valid,
    else `createdAt`), then the slug."""
    f = facts(meta)
    return store_lib.parse_time(f['updated'] or f['created']), f['slug']


def index_row(meta, eager):
    f = facts(meta)
    size = byte_size(meta)
    view = '/v/' + f['slug']
    e = html.escape
    repo_cell = (f'<button type="button" class="repo" title="Filter by this repo">{e(f["repo"])}</button>'
                 if f['repo'] else '<span class="none">none</span>')
    # The Updated column: the time of the last change first. An edited artifact shows its created time below it.
    changed = f['updated'] or f['created']
    created = f'<span class="created">created {time_tag(f["created"])}</span>' if f['updated'] else ''
    # Start the first pictures in the parser. The rest wait for index.js to resolve legacy fragment links.
    key = meta.get('_thumbnail')
    source = 'src' if eager else 'loading="lazy" data-src'
    image = (f'<img alt="" width="1280" height="800" {source}="/a/{f["slug"]}?thumb={key}">'
             if key else '')
    row_key = ' '.join((f['slug'], f['version'], key or '', f['title']))
    return (f'<tr data-key="{e(row_key)}" data-slug="{e(f["slug"])}">'
            f'<td class="thumb"><a href="{view}" tabindex="-1" aria-hidden="true">'
            f'<span class="tile">{e(f["tile"])}</span>{image}</a></td>'
            f'<td class="name" data-sort="{e(f["title"].lower())}">'
            f'<div class="title-block"><a class="title" href="{view}">{e(f["title"])}</a>'
            f'<span class="file">{e(f["file"])}</span></div>'
            f'<div class="row-actions"><a class="download" href="/d/{e(f["slug"])}" download>Download</a> '
            '<button type="button" class="row-action remove">Archive</button></div></td>'
            f'<td data-sort="{e(f["label"])}"><span class="type">{e(f["label"])}</span></td>'
            f'<td data-sort="{e(f["repo"].lower())}">{repo_cell}</td>'
            f'<td data-sort="{e(changed)}">{time_tag(changed)}{created}</td>'
            f'<td class="size" data-sort="{size}" data-sort-type="number">{human_size(size)}</td>'
            '</tr>')


SERVER_NAME = 'servr'
# The name of the server in the mark of the band. Its last letter has the brand color (.mark-r in web/index.css). The
# letters stay one word with no space, so a screen reader and a copy get the plain name.
MARK_NAME = f'{SERVER_NAME[:-1]}<span class="mark-r">{SERVER_NAME[-1]}</span>'


# The head of each page of the server origin. theme.js is a plain script before the styles: it sets the theme before
# the first paint (web/theme.js). `scripts` holds the module script of the page, or nothing.
PAGE_HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="text-scale" content="scale">
<title>{title}</title>
<script src="/static/theme.js"></script>
<link rel="stylesheet" href="/static/theme.css">
<link rel="stylesheet" href="/static/index.css">
{scripts}</head>
"""
# The Theme list of the band. It needs theme.js, which shows it.
THEME_LIST = ('<label class="theme-control" hidden>Theme <select data-theme-picker>'
              + ''.join(f'<option value="{value}">{html.escape(label)}</option>' for value, label in THEME_CHOICES)
              + '</select></label>')
# The logout link of the band. A GET: PAGE_POLICY keeps form-action 'none'. On loopback a cross-site GET carries no
# Strict cookie, so it ends no session. On the public origin GET /logout only shows a form (logout_route).
LOGOUT = '<a class="logout" href="/logout">Log out</a>'


# The script of the count badges of a server-drawn band. The Walkr page through a front and the memory viewer inside
# servr load the same file.
BAND_COUNTS_SCRIPT = '<script type="module" src="/static/band-counts.js"></script>'


def section_links(current=None):
    """The links to the sections of the web app, for the band of a page, in two groups: Live (Artifactr, Walkr and
    Chatr) and Preview (Configuratr, Travelr and Memory).
    The Walkr page (packages/walkr/src/compare-server.js), the memory viewer (packages/memory/ui/index.html) and the
    Svelte app (packages/servr/app/src/lib/client/shell.ts) draw the same small markup themselves. The links are paths
    only. `current` marks the section of the page. The script BAND_COUNTS_SCRIPT after the links puts the count badges
    on the Artifactr and Walkr links (web/band-counts.js, the read band_counts_read)."""
    live = [('artifactr', '/artifactr', 'Artifactr'), ('walkr', '/walkr', 'Walkr')]
    if phone_routes is not None:
        live.append(phone_routes.nav_link())
    groups = (('Live', tuple(live)),
              ('Preview', (('configuratr', '/configuratr', 'Configuratr'), ('travelr', '/travelr', 'Travelr'),
                           ('memory', memory_front.PREFIX + '/', 'Memory'))))
    return ('<nav class="app-nav" aria-label="Sections">'
            + ''.join(f'<span class="nav-group" role="group" aria-label="{group}">'
                      f'<span class="nav-label" aria-hidden="true">{group}</span>'
                      + ''.join(f'<a href="{path}"' + (' aria-current="page"' if name == current else '')
                                + f'>{label}</a>' for name, path, label in links) + '</span>'
                      for group, links in groups) + '</nav>' + BAND_COUNTS_SCRIPT)


SKIP_LINK = '<a class="skip-link" href="#main">Skip to main content</a>'

LIST_BAND = """\
<body data-state="{state}">
""" + SKIP_LINK + """
<header class="band">
<a class="mark" href="/">""" + MARK_NAME + """</a>
{sections}
<h1 class="page-name">{title}</h1>
<p class="facts">{facts}</p>
<span class="band-end">""" + THEME_LIST + LOGOUT + """</span>
<p id="note" class="note" role="status" hidden></p>
</header>
"""
# Only the two classic Artifactr lists have the phone menu. Keep the status line outside the closed menu.
ARTIFACTR_BAND = """\
<body class="artifact-list" data-state="{state}">
""" + SKIP_LINK + """
<header class="band">
<a class="mark" href="/">""" + MARK_NAME + """</a>
<h1 class="page-name">{title}<span id="list-total" class="phone-only"> ({total})</span></h1>
<details class="list-menu"><summary aria-controls="list-tools">Menu</summary></details>
<div id="list-tools">
{sections}
<p class="facts">{facts}</p>
<span class="band-end">""" + THEME_LIST + LOGOUT + """</span>
</div>
<p id="note" class="note" role="status" hidden></p>
</header>
<main id="main" tabindex="-1">
"""

# The page has the table also with no artifact, so the live refresh can add the first row. The tools need the
# script, so they are hidden until it runs. The gallery view is the same table with other style rules; index.js
# fills the sort list from the column heads. The button "New only" shows once the band read names the rows that the
# user has not opened (index.js, web/band-counts.js). On a phone the button "Filters" opens the panel with the other
# controls, and its count names the settings of the panel that differ from the default; a wider window shows the panel
# in the row and no button (index.css).
INDEX_TABLE = """<search id="tools" class="tools" hidden>
<input id="filter" class="filter" type="search" placeholder="Filter by title, file, repo or type"
 aria-label="Filter the artifacts" autocomplete="off">
<button id="filters" class="filters" type="button" aria-expanded="false" aria-controls="filter-panel">Filters<span
 class="filters-count" hidden></span></button>
<div id="filter-panel" class="filter-panel">
<button id="new-only" class="new-only" type="button" aria-pressed="false" hidden>New only</button>
<label>Repo <select id="repo"><option value="">All repos</option>{repos}</select></label>
<div id="views" class="views" role="group" aria-label="View"><button type="button" data-view="table"
 aria-pressed="true">Table</button><button type="button" data-view="gallery" aria-pressed="false">Gallery</button></div>
<label class="sorter">Sort <select id="sort"></select></label>
</div>
</search>
{top_pager}
<p id="empty" class="empty" tabindex="-1"{empty_hidden}>No artifact is on the main list.</p>
<p id="nomatch" class="empty" hidden>No artifact matches the filter.</p>
<table id="artifactr" data-page="{page}"{table_hidden}>
<thead><tr>
<th scope="col" class="thumb"><span class="hidden-label">Preview</span></th>
<th scope="col" data-column="name" aria-sort="none"><button type="button">Name<span class="dir" aria-hidden="true"></span></button></th>
<th scope="col" data-column="type" aria-sort="none"><button type="button">Type<span class="dir" aria-hidden="true"></span></button></th>
<th scope="col" data-column="repo" aria-sort="none"><button type="button">Repo<span class="dir" aria-hidden="true"></span></button></th>
<th scope="col" data-column="updated" aria-sort="descending"><button type="button">Updated<span class="dir" aria-hidden="true"></span></button></th>
<th scope="col" data-column="size" aria-sort="none"><button type="button">Size<span class="dir" aria-hidden="true"></span></button></th>
</tr></thead>
<tbody>
{rows}
</tbody>
</table>
{bottom_pager}
"""


def retention_text(items):
    try:
        days = store_lib.retention_of(store_lib.load_config())
    except store_lib.ConfigError:
        return 'Retention: unknown (the configuration file is not valid)'
    # Keep the expiry with this snapshot. A later config change must not rewrite the old side of /changes.
    for meta in items:
        meta['_expires'] = store_lib.expiry(meta, days)
    return 'Retention: none' if days is None else f'Retention: {days} day' + ('' if days == 1 else 's')


def page(body, status=200, policy=PAGE_POLICY):
    return Answer(status, versioned_html(body).encode('utf-8'), 'text/html; charset=utf-8',
                  {'Content-Security-Policy': policy})


def private_page(body, policy=PAGE_POLICY, title=None):
    """Keep the classic page hidden until the guard runs, including when its script fails to load. A page whose title
    names a private item sends a neutral title in its head and gives `title` here: the guard shows it at a normal load
    and after a good check."""
    # PAGE_HEAD and Travelr have different heads. Wrap the contents of either body before any private markup.
    head, rest = body.split('</head>', 1)
    opening, rest = rest.split('>', 1)
    contents, end = rest.rsplit('</body>', 1)
    body = (head + '<noscript><link rel="stylesheet" href="/static/noscript.css"></noscript>\n</head>'
            + opening + '>\n<p id="session-retry">Page hidden. <a href="">Reload the page</a>.</p>\n'
            '<div id="private-page" hidden' + ('' if title is None else f' data-title="{html.escape(title)}"')
            + '><script src="/static/session-guard.js"></script>'
            + contents + '</div></body>' + end)
    answer = page(body, policy=policy)
    answer.headers['Cache-Control'] = 'private, no-cache'
    return answer


def listing(server, fresh):
    """(the artifacts of the store, the retention text, the state value). With `fresh` (the index and the viewer)
    the server reads the store again. Else (/api/state) it takes the last read while it is younger than
    STATE_SECONDS. One read runs at a time, so the last read is never older than a page that the server sent. Each
    read also goes into server.listing_states under its state value, the last LISTING_STATES of them, for the
    changes read of the app page (artifactr_changes)."""
    with server.listing_lock:
        began = time.monotonic()
        if fresh or server.listed is None or began - server.listed[0] >= STATE_SECONDS:
            items = store_lib.artifacts(server.store)
            for meta in items:
                ready = not store_lib.archived(meta) and store_lib.thumbnail_exists(server.store, meta)
                meta['_thumbnail'] = store_lib.thumbnail_key(meta) if ready else None
            retention = retention_text(items)
            server.listed = (began, items, retention, store_lib.state(items, retention))
            states = server.listing_states
            states[server.listed[3]] = items
            states.move_to_end(server.listed[3])
            while len(states) > LISTING_STATES:
                states.popitem(last=False)
        return server.listed[1:]


def active_app(handler, name):
    """The active app build when `appPages` names the section `name` and a build of the current app source exists;
    else None."""
    manager = getattr(handler.server, 'app_manager', None)
    return manager.current() if manager is not None and name in manager.pages else None


def app_version(handler, answer):
    """The version rule of the app: a 200 answer of a read below /api/v1/ carries the version of the active build
    (app_build.VERSION_HEADER), so a shell of another build reads no answer of this server and reloads. A refusal
    carries no version."""
    if answer.status != 200 or not handler.path.startswith('/api/v1/'):
        return
    manager = getattr(handler.server, 'app_manager', None)
    app = manager.current() if manager is not None else None
    if app is not None:
        answer.headers[app_build.VERSION_HEADER] = app.version


def app_page(handler, name, policy=None, head_transform=None):
    """The built SvelteKit fallback page for the section `name` when `appPages` names it and a build of the current
    app source exists; else None, and the caller draws its classic page. `policy` and `head_transform`: the policy
    and the head of the section (AppBuild.page_response); the other sections keep PAGE_POLICY and the head of the
    build."""
    app = active_app(handler, name)
    if app is None:
        return None

    def version_head(raw):
        # Leave the inline boot script byte-for-byte intact for the CSP hash. Lazy imports also need the
        # running server's versions, not the ones present when the optional app was built.
        doc = head_transform(raw) if head_transform else raw
        head, end, rest = doc.decode('utf-8').partition('</head>')
        lazy = ('chat-markdown.js', 'vendor/marked.umd.js') + getattr(phone_routes, 'APP_IMPORTS', ())
        links = ''.join(f'<meta name="servr-static" content="{static_url(file)}">' for file in lazy)
        return (versioned_html(head) + links + end + rest).encode('utf-8')

    body, headers = app.page_response(handler.headers, handler.path, policy=policy, head_transform=version_head)
    return Answer(200, body, 'text/html; charset=utf-8', headers)


def list_head(handler, title, script, state, total, band_facts):
    scripts = page_scripts(handler, f'<script type="module" src="/static/{script}"></script>\n')
    return (PAGE_HEAD.format(title=title, scripts=scripts)
            + ARTIFACTR_BAND.format(title=title, state=state, total=total, facts=band_facts,
                                    sections=section_links('artifactr')))


def pager(handler, result, position='top'):
    """Previous and next links work without a script, including in the archive. Absent on a one-page list."""
    number, pages = result['page'], result['pages']
    if pages <= 1:
        return ''
    query = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)

    def link(target, label):
        if not 1 <= target <= pages:
            return f'<span class="pager-btn" aria-disabled="true">{label}</span>'
        params = urlencode({**query, 'page': [target]}, doseq=True)
        return f'<a class="pager-btn" href="?{html.escape(params)}">{label}</a>'

    live = ' aria-live="polite"' if position == 'top' else ''
    label = 'Artifact pages' if position == 'top' else 'Artifact pages (bottom)'
    return (f'<nav class="pager pager-{position}" aria-label="{label}"'
            f' data-pager="{position}" data-page="{number}">'
            f'{link(number - 1, "Previous")}<span class="pager-status"{live}>Page {number} of {pages}</span>'
            f'{link(number + 1, "Next")}</nav>')


def artifact_count(total):
    return f'{total} artifact' + ('' if total == 1 else 's')


def index(handler, match):
    answer = app_page(handler, 'artifactr')
    if answer is not None:
        return answer
    result = artifactr_page(handler, 'live', classic=True)
    items, archived = result['items'], result['counts']['archived']
    band_facts = (f'<span id="shown">{artifact_count(result["total"])}</span>'
                  f'<a id="archived" data-count="{archived}" href="/artifactr/archive">{archived} archived</a>'
                  f'<span>{html.escape(result["retention"])}</span>')
    body = list_head(handler, 'Artifactr', 'index.js', result['state'], result['total'], band_facts)
    repos = sorted(result['repos'], key=lambda option: (not option['name'], option['name'].lower()))
    options = ''.join(f'<option value="{html.escape(option["name"])}">'
                      f'{html.escape(option["name"] or "No repo")} ({option["count"]})</option>' for option in repos)
    rows = '\n'.join(index_row(meta, eager=i < 6) for i, meta in enumerate(items))
    body += INDEX_TABLE.format(rows=rows, repos=options,
                               page=result['page'], top_pager=pager(handler, result, 'top'),
                               bottom_pager=pager(handler, result, 'bottom'),
                               empty_hidden=' hidden' if result['counts']['live'] else '',
                               table_hidden='' if items else ' hidden')
    return private_page(body + '</main>\n</body>\n</html>\n', policy=INDEX_POLICY)


def archive_row(meta):
    f = facts(meta)
    e = html.escape
    return (f'<tr data-slug="{f["slug"]}"><td><a href="/v/{f["slug"]}">{e(f["title"])}</a></td>'
            f'<td><span class="phone-only type">{e(f["label"])}</span>{e(f["file"])}</td>'
            f'<td><span class="phone-only">Repo: </span>{e(f["repo"]) or "none"}</td>'
            f'<td><span class="phone-only">Created: </span>{time_tag(f["created"])}</td>'
            f'<td class="size">{human_size(byte_size(meta))}</td><td class="actions"><div class="row-actions">'
            '<button type="button" class="row-action primary" data-action="restore">'
            'Restore</button> <button type="button" class="row-action danger" data-action="delete"'
            ' data-confirm="Confirm delete">Delete</button></div></td></tr>')


def archive_page(handler, match):
    answer = app_page(handler, 'artifactr')
    if answer is not None:
        return answer
    result = artifactr_page(handler, 'archived', classic=True)
    items = result['items']
    live = result['counts']['live']
    band_facts = (f'<a id="live-count" class="phone-only" href="/artifactr">{artifact_count(live)}</a>'
                  f'<span id="archive-count">{result["total"]} archived</span>'
                  f'<span id="retention" class="phone-only">{html.escape(result["retention"])}</span>')
    body = list_head(handler, 'Archive', 'archive.js', result['archiveState'], result['total'], band_facts)
    body += '<p class="back"><a href="/artifactr">Back to artifactr</a></p>' + pager(handler, result, 'top')
    body += '<p id="empty"' + (' hidden' if items else '') + '>No artifact is archived.</p>'
    if items:
        columns = ('Title', 'File', 'Repo', 'Created', 'Size', 'Action')
        body += ('<table id="archive"><thead><tr>' + ''.join(f'<th scope="col">{col}</th>' for col in columns)
                 + '</tr></thead><tbody>' + '\n'.join(archive_row(meta) for meta in items) + '</tbody></table>'
                 + pager(handler, result, 'bottom'))
    return private_page(body + '</main></body></html>')


VIEWER_BODY = """\
<body class="viewer" data-slug="{slug}" data-version="{version}">
""" + SKIP_LINK + """
<header class="band">
<a class="mark" href="/">""" + MARK_NAME + """</a>
<h1 class="name">{title}</h1>
<details class="viewer-menu"><summary aria-controls="viewer-tools">Menu</summary></details>
<div id="viewer-tools">
""" + section_links('artifactr') + """
<span class="page-name">{label}</span>
<p class="facts">{facts}</p>
<nav class="nav">{nav}</nav>
<span class="band-end">""" + THEME_LIST + LOGOUT + """</span>
</div>
<p id="note" class="note" role="status" hidden><span id="note-text"></span>
<button id="reload" type="button" hidden>Reload</button></p>
</header>
<main id="main" tabindex="-1">
{frame}
</main>
</body>
</html>
"""
# The frame of the viewer. An HTML artifact keeps its own colors, so its frame loads at once.
FRAME = '<iframe class="frame" src="/a/{slug}" sandbox="{sandbox}" title="{title}"></iframe>'
# A Markdown view takes the theme of the page from the query `theme`. viewer.js knows the theme and sets the address
# of the frame from data-src, so the view never shows the other theme first. With no script, the frame of the
# noscript element shows the view in Torch Light.
THEMED_FRAME = ('<iframe class="frame" hidden data-src="/a/{slug}" sandbox="{sandbox}" title="{title}"></iframe>\n'
                '<noscript>' + FRAME + '</noscript>')


def viewer(handler, match):
    """The viewer page: a slim bar on the server origin and the artifact in a sandboxed frame. This page is not
    sandboxed, so each value of meta.json goes out escaped."""
    slug = match.group('slug')
    items = listing(handler.server, fresh=True)[0] if store_lib.SLUG.fullmatch(slug) else []
    meta = next((item for item in items if item['slug'] == slug), None)
    view = view_of(meta)
    if view is None:
        return not_found()
    f = facts(meta)
    e = html.escape
    shown = [e(value) for value in (f['file'], f['repo']) if value]
    shown.append('created ' + time_tag(f['created']))
    if f['updated']:
        shown.append('updated ' + time_tag(f['updated']))
    # The newest artifact comes first, so the newer neighbor has the lower place.
    nav = []
    if store_lib.archived(meta):
        shown.append('Archived')
    else:
        live = [item['slug'] for item in items if not store_lib.archived(item)]
        place = live.index(slug)
        if place > 0:
            nav.append(f'<a href="/v/{e(live[place - 1])}" rel="prev">Newer</a>')
        if place + 1 < len(live):
            nav.append(f'<a href="/v/{e(live[place + 1])}" rel="next">Older</a>')
    nav.append(f'<a href="/d/{e(slug)}" download>Download</a>')
    nav.append(f'<a class="alone" href="/a/{e(slug)}" target="_blank" rel="noopener">Open alone</a>')
    if handler.command == 'GET':
        # The badge of the band counts the artifacts that the user has not opened: this view opens one.
        try:
            handler.server.seen.mark(request_user(handler), slug, items, handler.server.store)
        except OSError as error:
            log(f'band counts: seen mark not written: {type(error).__name__}')
    frame = THEMED_FRAME if view[1] is markdown_view else FRAME
    head = PAGE_HEAD.format(title='Artifactr',
                            scripts=page_scripts(handler, '<script type="module" src="/static/viewer.js"></script>\n'))
    return private_page(head + VIEWER_BODY.format(
        title=e(f['title']), slug=e(slug), version=e(f['version']), label=e(f['label']),
        facts=''.join(f'<span>{part}</span>' for part in shown), nav=''.join(nav),
        frame=frame.format(slug=e(slug), sandbox=SANDBOX, title=e(f['title']))), title=f['title'] + ' - Artifactr')


def api_state(handler, match):
    """The live state for the index and the viewer: a hash of the list and the retention, the count, and with a slug
    the version of that artifact (null when it is gone). The answer can be up to STATE_SECONDS old."""
    slug = match.group('slug')
    if slug is not None and not store_lib.SLUG.fullmatch(slug):
        return text(404, 'not found')
    items, retention, state = listing(handler.server, fresh=False)
    data = {'state': state, 'count': len(items)}
    if slug is None:
        # The archive updates its menu without reloading the rows or closing the menu.
        archived = [meta for meta in items if store_lib.archived(meta)]
        data['archiveState'] = store_lib.state(archived, retention)
        data['liveText'] = artifact_count(len(items) - len(archived))
        data['retention'] = retention
    else:
        data['artifact'] = next(({'version': store_lib.version(meta)} for meta in items if meta['slug'] == slug),
                                None)
    return Answer(200, json.dumps(data).encode('utf-8'), 'application/json')


def browse(handler, match):
    return Answer(302, b'', headers={'Location': '/artifactr'})


# The root page and the Walkr page: links are paths only (no scheme, host or port), because Sheprd shows the pages
# through a tunnel on another port.
SIMPLE_BODY = """\
<body>
""" + SKIP_LINK + """
<header class="band">
{name}
{sections}
<span class="band-end">""" + THEME_LIST + LOGOUT + """</span>
</header>
<main class="{main}" id="main" tabindex="-1">
{body}
</main>
</body>
</html>
"""


def simple_page(title, body, status=200, section=None, scripts='', main='plain', policy=PAGE_POLICY):
    """A page with the band and `body` (HTML). The band shows the name of the server, the links to the
    sections (`section` marks the one of this page) and the title of the page. `scripts` goes into the head, and
    `main` is the class of the main element. `policy` is its Content-Security-Policy."""
    e = html.escape
    name = (f'<h1 class="mark">{MARK_NAME}</h1>' if title == SERVER_NAME
            else f'<a class="mark" href="/">{MARK_NAME}</a>\n<h1 class="page-name">{e(title)}</h1>')
    return page(PAGE_HEAD.format(title=e(title), scripts=scripts)
                + SIMPLE_BODY.format(name=name, sections=section_links(section), body=body, main=main), status, policy)


def not_found():
    """The answer for an address that names no page: a page for a person, with the way back."""
    return simple_page('Not found', '<p>This address names no page of this server.</p>\n'
                                    '<p><a href="/artifactr">Open the index of the artifacts</a></p>', 404)


def root(handler, match):
    """The root page: one link for each module. The Walkr link is there also without Walkr: its page says so."""
    chat_row = phone_routes.root_row() if phone_routes is not None else ''
    body = ('<ul class="modules">\n'
            '<li><a href="/artifactr">Artifactr</a> <span>The stored HTML and Markdown pages.</span></li>\n'
            '<li><a href="/walkr">Walkr</a> <span>The review page: compare options, pick one and comment.</span></li>\n'
            '<li><a href="/memory/">Memory</a> <span>The memory viewer: the memories of your agent memory systems.</span></li>\n'
            '<li><a href="/travelr">Travelr</a> <span>The progress overview: recent sessions, initiatives, workstreams and stale issues.</span></li>\n'
            + chat_row
            + '<li><a href="/configuratr">Configuratr</a> <span>The kit of this host: modules, harness settings, skills and model defaults. Edits on the local address only.</span></li>\n'
            '</ul>')
    return simple_page(SERVER_NAME, body)


def local_request(handler):
    """True for a request of the local address: not the public origin and not the serve host."""
    return public_of(handler) is None and handler.tailnet is None


def configuratr_data(handler):
    """(data, links, edit) of the Configuratr page and of its inventory read: the data of configuratr_page.gather, the
    other hosts of the config (configuratr_snapshot.settings), and `edit`, true on the local address only. With `edit`
    the data also holds the lock notes and the version token of the skills table, and the snapshot button."""
    config = read_config_object()
    data = configuratr_page.gather(config, handler.server.configuratr)
    links = configuratr_snapshot.settings(config)
    data['note'] = ' '.join(part for part in (data['note'], links['note']) if part)
    edit = local_request(handler)
    if edit:
        # The boxes of the skills table: the lock note of each cell and the version token of the places.
        configuratr_skills.annotate(data, config)
        data['snapshotButton'] = configuratr_snapshot.button_facts(links['snapshot'])
    return data, links, edit


def configuratr(handler, match):
    """The Configuratr page: the kit of this host (configuratr_page.py). On the local address it has the edit controls
    of the allow-listed keys (configuratr_write.py); on the public address it is read-only. After the first inventory
    read, requests answer from the last result and refresh it in the background after configuratr_page.INVENTORY_SECONDS.
    The band names the other hosts of the config (configuratr_snapshot.py): it reads files of this host only, and runs
    no command. When `appPages` names `configuratr` and a build matches, the answer is the app page, with no read of
    the kit: the app reads configuratr_inventory and configuratr_explanation."""
    answer = app_page(handler, 'configuratr')
    if answer is not None:
        return answer
    data, links, edit = configuratr_data(handler)
    e = html.escape
    band_facts = (f'<span>Host <strong>{e(data["host"])}</strong></span>'
                  f'<span>Inventory read {e(data["time"])}</span>'
                  + configuratr_snapshot.hosts_html(links['hosts'], store_lib.store_dir()))
    head = PAGE_HEAD.format(title='Configuratr', scripts=page_scripts(handler, (
        '<link rel="stylesheet" href="/static/configuratr.css">\n'
        '<link rel="stylesheet" href="/static/configuratr-look.css">\n'
        '<script defer src="/static/vendor/marked.umd.js"></script>\n'
        '<script type="module" src="/static/configuratr.js"></script>\n')))
    band = LIST_BAND.format(title='Configuratr', state='', facts=band_facts, sections=section_links('configuratr'))
    return private_page(head + band + configuratr_page.render(data, edit=edit) + '\n</body>\n</html>\n')


def configuratr_inventory(handler, match):
    """GET /api/v1/configuratr/inventory: the data of the Configuratr page with no explanation text
    (configuratr_page.inventory), from the same scrubbed data as the classic page. `edit` is true on the local address
    only; only then the answer holds the facts of the edit controls (the lock notes, the version token of the skills
    table, the snapshot button)."""
    data, links, edit = configuratr_data(handler)
    hosts = configuratr_snapshot.hosts_data(links['hosts'], store_lib.store_dir())
    body = json.dumps(configuratr_page.inventory(data, edit, hosts), ensure_ascii=False)
    return Answer(200, body.encode('utf-8'), 'application/json')


def configuratr_explanation(handler, match):
    """GET /api/v1/configuratr/explanations/<id>: one explanation of the Configuratr page, with the part of the module
    guide as Markdown. `id` is the anchor of the explanation (x-<name>), percent-encoded. It runs no inventory."""
    ident = unquote(match.group('id'))
    found = next((item for item in configuratr_page.explanation_list(read_config_object()) if item['id'] == ident),
                 None)
    if found is None:
        return json_error(404, 'NOT_FOUND', 'No explanation of the Configuratr page has this id.')
    body = json.dumps(configuratr_page.explanation(found), ensure_ascii=False)
    return Answer(200, body.encode('utf-8'), 'application/json')


# The writes of the Configuratr page: path -> action. They are not in ROUTES, so a public request and a request of the
# serve host answer 404 before the login (public_route, tailnet_admission). The skills actions turn kit skills on or
# off (configuratr_skills.py); snapshot uploads the read-only page to the artifactr store (configuratr_snapshot.py).
CONFIGURATR_WRITES = {'/api/configuratr/preview': 'preview', '/api/configuratr/save': 'save',
                      '/api/configuratr/skills/preview': 'skills_preview',
                      '/api/configuratr/skills/save': 'skills_save', '/api/configuratr/snapshot': 'snapshot'}


def configuratr_snapshot_answer(handler, config, wait=True):
    """The answer of a snapshot upload, or of a failure before it: an upload never fails the request that asks for
    it."""
    try:
        return configuratr_snapshot.take(config, handler.server.configuratr, log, wait=wait)
    except Exception as error:  # noqa: BLE001 - a save stays saved; the answer names the failure.
        log(f'configuratr snapshot: failed before the upload ({type(error).__name__})')
        return {'ok': False, 'slug': None, 'time': None, 'configLine': None,
                'reason': f'The snapshot failed before the upload ({type(error).__name__}).'}


def configuratr_write_route(handler, action):
    """POST /api/configuratr/preview and /api/configuratr/save: one allow-listed entry of a harness settings file or
    of the Herdr role table; POST /api/configuratr/skills/preview and /api/configuratr/skills/save: kit skills on or
    off for each harness; POST /api/configuratr/snapshot: a new snapshot of the read-only page (body {}). The local
    address only, a live login session (the CLI token is not enough), the own Origin, a JSON body up to the BODY_LIMIT
    of the module and a client socket of the user of this server. After a save, with the key configuratr.snapshot
    set, the answer also holds `snapshot`: the result of a new snapshot."""
    if not local_request(handler):
        return not_found()
    skills = action.startswith('skills_')
    obj, refusal = read_json_post(handler, configuratr_skills.BODY_LIMIT if skills else configuratr_write.BODY_LIMIT)
    if refusal is not None:
        return refusal
    status, reason = check_peer(handler)
    if reason:
        return json_error(status, 'FORBIDDEN' if status == 403 else 'BUSY', reason)
    config = read_config_object()
    if action == 'snapshot':
        if obj:
            return json_error(400, 'INVALID_REQUEST', 'The body of a snapshot is {}.')
        result = configuratr_snapshot_answer(handler, config)
        return Answer(200 if result['ok'] else 502, json.dumps(result, ensure_ascii=False).encode('utf-8'),
                      'application/json')
    try:
        if skills:
            result = getattr(configuratr_skills, action.removeprefix('skills_'))(config, obj)
        else:
            files, home = configuratr_write.paths(config, xdg=os.environ.get('XDG_CONFIG_HOME'))
            result = getattr(configuratr_write, action)(files, home, obj)
    except configuratr_write.Refusal as refused:
        return json_error(refused.status, refused.code, refused.message)
    log(f'configuratr {action}: {result["file"]} changed={result["changed"]}')
    if action in ('save', 'skills_save') and configuratr_snapshot.settings(config)['snapshot']:
        result['snapshot'] = configuratr_snapshot_answer(handler, config, wait=False)
    return Answer(200, json.dumps(result, ensure_ascii=False).encode('utf-8'), 'application/json')


def travelr(handler, match):
    """The Travelr progress overview page: the built SvelteKit fallback page when `appPages` names `travelr` and a
    matching build exists, else the classic page drawn from `<state_dir>/travelr/page.json`."""
    answer = app_page(handler, 'travelr')
    if answer is not None:
        return answer
    if match.group('rest'):
        return not_found()
    body = travelr_page.render_file(travelr_page.page_path(store_lib.state_dir()),
                                    SERVER_NAME, section_links('travelr'), THEME_LIST, LOGOUT)
    return private_page(body)


def app_file(handler, match):
    """A built asset file below `/_app/` from the active app build (or previous kept build for immutable chunks)."""
    manager = getattr(handler.server, 'app_manager', None)
    found = manager.file_response('/_app/' + match.group('name'), handler.headers) if manager is not None else None
    if found is None:
        return not_found()
    body, content_type, headers = found
    return Answer(200, body, content_type, headers)


def request_user(handler):
    """The user of a request that passed the login: the owner login of the serve host, the Authentik user of the
    public origin, else the admin login of this server (also a local request with the CLI token and no session)."""
    return handler.tailnet[1] if handler.tailnet else (handler.proxy_user or login_lib.USER)


def api_session(handler, match):
    """GET /api/v1/session: the signed-in identity of this request, for the app shell band, and the sections that
    the app serves (`appPages`). The shell makes a full-load link to each other section, so a section that leaves
    `appPages` gets its classic page again (the rollback)."""
    user = request_user(handler)
    manager = getattr(handler.server, 'app_manager', None)
    pages = sorted(manager.pages) if manager is not None else []
    return Answer(200, json.dumps({'user': user, 'role': 'admin', 'appPages': pages}).encode('utf-8'),
                  'application/json')


def band_counts_read(handler, match):
    """GET /api/v1/band/counts: the counts of the badges of the band for the user of the request (request_user):
    the artifacts that the user has not opened yet (band_counts.SeenMarks) and the Walkr sessions that wait for the
    owner (band_counts.WalkrWaiting). Each count has the label of its badge. The Artifactr count also names its
    artifacts (`slugs`): the Artifactr list marks these rows "New", so the marks and the badge come from one read. A
    count that cannot be read now is left out, so the band shows no badge for it and the list no mark."""
    counts = {}
    try:
        items = listing(handler.server, fresh=False)[0]
        slugs = handler.server.seen.unseen(request_user(handler), items)
        counts['artifactr'] = {'count': len(slugs), 'label': band_counts.artifact_label(len(slugs)), 'slugs': slugs}
    except Exception as error:
        log(f'band counts: artifactr: {type(error).__name__}')
    try:
        count = handler.server.walkr_waiting.count()
        if count is not None:
            counts['walkr'] = {'count': count, 'label': band_counts.walkr_label(count)}
    except Exception as error:
        log(f'band counts: walkr: {type(error).__name__}')
    return Answer(200, json.dumps({'counts': counts}).encode('utf-8'), 'application/json')


# listing() keeps the last LISTING_STATES reads for the changes read; an older state answers `reset`.
LISTING_STATES = 8
ARTIFACTR_LISTS = ('live', 'archived')
ARTIFACTR_CURSOR = re.compile(r'[A-Za-z0-9_-]{1,400}')


def artifactr_item(meta):
    """ArtifactrItem of packages/servr/api/openapi.json: the facts of one artifact for the app page."""
    f = facts(meta)
    item = {'slug': f['slug'], 'title': f['title'], 'file': f['file'], 'repo': f['repo'], 'type': f['label'],
            'created': f['created'], 'updated': f['updated'] or None, 'version': f['version'],
            'revision': store_lib.revision(meta), 'moveId': store_lib.move_id(meta),
            'size': byte_size(meta), 'archived': store_lib.archived(meta),
            'thumbnail': meta.get('_thumbnail')}
    if item['archived']:
        item['archivedAt'] = meta['archivedAt']
    if '_expires' in meta:
        item['expires'] = meta['_expires']
    origin = store_lib.title_from(meta)
    if origin in (store_lib.GIVEN, store_lib.CONTENT, store_lib.FILE):
        item['titleFrom'] = origin
    return item


def archive_order(meta):
    """The order key of the archive list: the created time, then the slug (the order of store_lib.artifacts)."""
    return store_lib.parse_time(meta['createdAt']), meta['slug']


def artifactr_counts(stored):
    archived = sum(1 for meta in stored if store_lib.archived(meta))
    return {'live': len(stored) - archived, 'archived': archived}


def one_query(handler, name):
    """The value of the query parameter `name`, None when it is absent, or the JSON 400 when it is there twice."""
    values = parse_qs(urlsplit(handler.path).query, keep_blank_values=True).get(name, [])
    if len(values) > 1:
        return None, json_error(400, 'INVALID_REQUEST', f'Send one {name}.')
    return (values[0] if values else None), None


def artifactr_page(handler, kind, cursor=None, *, classic=False):
    """One numbered page. Search, order, repo counts and seen marks apply to the entire selected list."""
    query = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
    # Saved app links can land on classic pages. Apply only options their controls support.
    if classic:
        if kind == 'archived':
            query = {'page': query.get('page', ['1'])}
        else:
            query.pop('group', None)
            if query.get('sort', [None])[0] == 'created':
                query.pop('sort')

    def param(name, default=None):
        return query.get(name, [default])[0]

    live = kind == 'live'
    size = 12 if live and param('view') == 'gallery' else 15
    requested = param('page', '1')
    number = int(requested) if re.fullmatch(r'[1-9][0-9]{0,8}', requested) else 1
    stored, retention, state = listing(handler.server, fresh=True)
    chosen = [meta for meta in stored if store_lib.archived(meta) != live]
    archive_state = None if live else store_lib.state(chosen, retention)
    repos = collections.Counter()
    words, repo_words = [], []
    for word in re.findall(r'repo:"[^"]*"|\S+', param('filter', '').lower()):
        if word.startswith('repo:'):
            quoted = re.fullmatch(r'repo:"(.*)"', word)
            repo_words.append(quoted[1] if quoted else word[5:])
        else:
            words.append(word)
    repo = param('repo')
    # As on the original index, zero unopened items turns off New only, not the whole list.
    unseen = set()
    if live and param('new') == '1':
        try:
            unseen = set(handler.server.seen.unseen(request_user(handler), stored))
        except OSError:
            pass  # As with a missing band read, do not hide any rows.
    grouped = param('group') == 'repo'
    column = param('sort', 'updated' if live else 'created')
    order = archive_order if grouped or column == 'created' else index_order
    # The store already orders by creation then slug, newest first. A stable group sort keeps that order.
    if order is index_order:
        chosen.sort(key=index_order, reverse=True)
    keyed = []
    for meta in chosen:
        f = facts(meta)
        repos[f['repo']] += 1
        if (unseen and f['slug'] not in unseen) or (repo is not None and f['repo'] != repo):
            continue
        search = ' '.join((f['title'], f['file'], f['repo'], f['label'])).lower()
        if any(name != f['repo'].lower() for name in repo_words) or any(word not in search for word in words):
            continue
        if grouped:
            key = (not f['repo'], f['repo'].casefold(), f['repo'])
        else:
            keys = {'name': f['title'].lower(), 'type': f['label'], 'repo': f['repo'].lower(),
                    'size': byte_size(meta), 'created': archive_order(meta), 'updated': store_lib.last_change(meta)}
            key = keys.get(column, keys['updated'])
        keyed.append((key, meta))
    keyed.sort(key=lambda pair: pair[0], reverse=not grouped and param('dir') != 'asc')
    chosen = [meta for _, meta in keyed]
    total = len(chosen)
    pages = max(1, (total + size - 1) // size)
    number = min(number, pages)
    start = (number - 1) * size
    if cursor is not None:
        # Older callers use the timestamp and slug of the last row, not a page number.
        try:
            if not ARTIFACTR_CURSOR.fullmatch(cursor):
                raise ValueError(cursor)
            mark = json.loads(base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)))
            if not (isinstance(mark, list) and len(mark) == 2 and all(isinstance(part, str) for part in mark)):
                raise TypeError(mark)
            mark = store_lib.parse_time(mark[0]), mark[1]
            if mark[0] is None:
                raise ValueError(cursor)
        except (ValueError, TypeError, RecursionError):
            return None
        start = next((i + 1 for i, meta in enumerate(chosen) if order(meta) == mark), None)
        if start is None:
            # Only descending time order has the same complete key as the legacy cursor.
            if grouped or column not in ('created', 'updated') or param('dir') == 'asc':
                return None
            start = next((i for i, meta in enumerate(chosen) if order(meta) < mark), total)
        number = min(start // size + 1, pages)
    items = chosen[start:start + size]
    after = None
    if items and start + size < total:
        last = items[-1]
        when = (facts(last)['updated'] or last['createdAt']) if order is index_order else last['createdAt']
        after = base64.urlsafe_b64encode(json.dumps([when, last['slug']]).encode()).decode().rstrip('=')
    result = {'state': state, 'retention': retention, 'counts': artifactr_counts(stored), 'items': items, 'next': after,
              'page': number, 'pages': pages, 'total': total,
              'repos': [{'name': name, 'count': count} for name, count in repos.items()]}
    if not live:
        # The global state still works with /changes. Archive pages ignore changes to live pictures.
        result['archiveState'] = archive_state
    return result


def artifactr_items(handler, match):
    """The JSON form of the same page as the classic index or archive."""
    kind, refused = one_query(handler, 'state')
    if refused is None:
        cursor, refused = one_query(handler, 'cursor')
    if refused is not None:
        return refused
    kind = kind or 'live'
    if kind not in ARTIFACTR_LISTS:
        return json_error(400, 'INVALID_REQUEST', 'The state is live or archived.')
    data = artifactr_page(handler, kind, cursor)
    if data is None:
        return json_error(400, 'BAD_CURSOR', 'The cursor is not the next value of an answer.')
    data['items'] = [artifactr_item(meta) for meta in data['items']]
    return Answer(200, json.dumps(data).encode('utf-8'), 'application/json')


def artifactr_changes(handler, match):
    """GET /api/v1/artifactr/changes?since=<state>: the change of both lists since the state value of an earlier
    answer: each artifact that is new or changed (also one that moved to or from the archive), and the slug of each
    artifact that left the store. A state that the server no longer keeps answers `reset`, with no item: the page
    then reads its list again."""
    since, refused = one_query(handler, 'since')
    if refused is not None:
        return refused
    if not since:
        return json_error(400, 'INVALID_REQUEST', 'Send the state value of an earlier answer in since.')
    stored, retention, state = listing(handler.server, fresh=False)
    with handler.server.listing_lock:
        before = handler.server.listing_states.get(since)
    data = {'state': state, 'reset': before is None, 'retention': retention, 'changed': [], 'removed': [],
            'counts': artifactr_counts(stored)}
    if before is not None and since != state:
        old = {meta['slug']: artifactr_item(meta) for meta in before}
        new = [artifactr_item(meta) for meta in stored]
        data['changed'] = [item for item in new if old.get(item['slug']) != item]
        present = {item['slug'] for item in new}
        data['removed'] = [slug for slug in old if slug not in present]
    return Answer(200, json.dumps(data).encode('utf-8'), 'application/json')


def travelr_json(read, *args):
    """The answer of one JSON read of the Travelr data (travelr_page.json_read): the data, or the JSON error that
    packages/servr/api/openapi.json names."""
    try:
        data = travelr_page.json_read(travelr_page.page_path(store_lib.state_dir()), read, *args)
    except travelr_page.ReadError as error:
        return json_error(error.status, error.code, error.message)
    return Answer(200, json.dumps(data).encode('utf-8'), 'application/json')


def travelr_summary(handler, match):
    """GET /api/v1/travelr/summary: the counts, the initiative rows, the repository heads and the first sessions."""
    return travelr_json(travelr_page.summary)


def travelr_sessions(handler, match):
    """GET /api/v1/travelr/sessions[?cursor=<next of an answer>]: one page of sessions, newest first."""
    cursors = parse_qs(urlsplit(handler.path).query, keep_blank_values=True).get('cursor', [])
    if len(cursors) > 1:
        return json_error(400, 'BAD_CURSOR', 'Send one cursor.')
    return travelr_json(travelr_page.session_page, *cursors)


def travelr_repo(handler, match):
    """GET /api/v1/travelr/repos/<name>: one repository card; the name is percent-encoded."""
    return travelr_json(travelr_page.repo_card, unquote(match.group('name')))


def travelr_initiative(handler, match):
    """GET /api/v1/travelr/initiatives/<id>: one initiative row and its path tree; `unsorted` is the Unsorted block."""
    return travelr_json(travelr_page.initiative_tree, unquote(match.group('id')))


def travelr_stale_issues(handler, match):
    """GET /api/v1/travelr/stale-issues: stale issue counts by reason and the list of stale issues."""
    return travelr_json(travelr_page.stale_issues)


def travelr_proposals(handler, match):
    """GET /api/v1/travelr/proposals: read-only proposed tracker updates for stale issues."""
    return travelr_json(travelr_page.proposals)


def read_json_post(handler, limit):
    """Validate method, session, Origin, Sec-Fetch-Site and JSON body for JSON POST routes."""
    if handler.command != 'POST':
        return None, Answer(405, b'method not allowed\n', headers={'Allow': 'POST'})
    if not handler.has_session and not live_session(handler):
        return None, json_error(401, 'UNAUTHORIZED', 'Log in on /login first.')
    foreign = same_origin_refusal(handler, origin_needed=True)
    if foreign:
        return None, json_error(403, 'FORBIDDEN', foreign)
    headers = handler.headers
    if len(headers.get_all('Content-Type', [])) != 1 or headers.get_content_type() != 'application/json':
        return None, json_error(415, 'INVALID_REQUEST', 'The content type must be application/json.')
    lengths = headers.get_all('Content-Length', [])
    if 'Transfer-Encoding' in headers or len(lengths) != 1 or not re.fullmatch(r'[0-9]+', lengths[0]):
        return None, json_error(411, 'INVALID_REQUEST', 'The body needs one whole Content-Length.')
    length = lengths[0].lstrip('0') or '0'
    if len(length) > 6 or int(length) > limit:
        return None, json_error(413, 'INVALID_REQUEST', f'The body is larger than {limit} bytes.')
    raw = handler.rfile.read(int(length))
    try:
        obj = json.loads(raw, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        obj = None
    if not isinstance(obj, dict) or len(raw) != int(length):
        return None, json_error(400, 'INVALID_REQUEST', 'The body must be a complete JSON object.')
    return obj, None


# At most CHECKS requests of the Walkr page and the Memory pass run the user check at one time. The check does not wait for a slot: a request
# with no free slot gets 503 at once, so no waiting threads pile up. The check reads at most one TCP table pass.
CHECKS = 4
CHECK_SLOTS = threading.BoundedSemaphore(CHECKS)
# One request of /walkr at a time past the user check: the record check and the run of walkr-compare. Only a request
# that passed the user check takes this lock, and many requests start no crowd of Node processes. On Linux the user
# check refuses a request of another user, so such a request never holds this lock. On macOS each request passes the
# user check, so a request of another local user can hold it.
OPEN_LOCK = threading.Lock()
# The values of Sec-Fetch-Site that pass; an absent header passes too. A public request (public_of) passes only with
# PUBLIC_SITES: a page on a sibling subdomain of the public origin is `same-site` and is not this server.
SITES = ('none', 'same-origin', 'same-site')
PUBLIC_SITES = ('none', 'same-origin')
# The fixed text page of each refusal of stale_record. It names the command for a shell, and it says that the command
# has no such check.
STALE_TEXT = ('<p>This server cannot prove that only the recorded Walkr server listens on the port of the Walkr '
              'record. <code>walkr-compare open</code> can send the agent token of the record to the program on that '
              'port, so this server did not run it.</p>\n<p>In a shell, <code>servr walkr-url</code> runs '
              '<code>walkr-compare open</code> with no such check and prints the address of the Walkr page. When no '
              'Walkr server of yours runs, remove the old record <code>~/.human-review/server.json</code> first.</p>')


def walkr_text(status, text, again=False, shell=True):
    """A text page of /walkr: `text` (HTML), with `again` a link to /walkr, and with `shell` the command that prints
    the address in a shell."""
    link = '<p><a href="/walkr">Open the Walkr page</a></p>\n' if again else ''
    hint = ('<p>In a shell, <code>servr walkr-url</code> prints the address of the Walkr page or the reason of a '
            'failure.</p>\n' if shell else '')
    body = f'{text}\n{link}{hint}<p><a href="/">Back to the root page</a></p>'
    return simple_page('Walkr', body, status, section='walkr')


def walkr_page(handler, match):
    """/walkr: with Walkr installed, `303 See Other` to the Compare page on this origin. The Location is a path only,
    so the port of this server stays, also through a tunnel. walkr_front.open_page gives the path; it starts the live
    Walkr server when none runs. The server has a thread for each request, so a slow start holds only this request.

    The path holds the page secret, a capability. The checks run cheap first, and a refused request runs nothing:
    1. foreign_page, on the headers only: 403. For a public request, Origin and Referer must name the public
       origin. Its page links to /walkr: a click there is a request of this server's
       page, and the page cannot be framed (PAGE_POLICY), so a foreign page cannot make that click.
    2. CHECK_SLOTS: 503 at once when CHECKS requests run the user check now.
    3. peer_refusal: on Linux, the TCP tables must name the user of this server for the client socket: 403. The slot
       goes back before the next step.
    4. OPEN_LOCK: one request at a time past this point; 503 when an earlier one holds it for OPEN_SECONDS. Only a
       request that passed step 3 waits here. On Linux, only requests of the user of this server wait for each other.
    5. stale_record: the evidence must show that only the recorded Walkr server listens on the port of the Walkr
       record: else 503 with STALE_TEXT.
    Walkr not installed: 200. No address came: 503 with a fixed reason and the exit code of the child, never its
    output. The answer holds no field of the Walkr record (no port, no PID, no agent token), and the log holds no page
    secret.

    The longest wait of a request of the owner: one table read of step 3 (TABLE_SECONDS), OPEN_SECONDS in step 4
    behind earlier requests of the owner, then its own record check and run (TABLE_SECONDS, the descriptor walk and
    OPEN_SECONDS). That is no hard bound: table_rows checks its time after each read. On Linux, a request of another
    user adds no wait: step 3 refuses it before OPEN_LOCK. On macOS, step 3 passes each request, so a request of
    another local user can hold OPEN_LOCK and make the owner's request wait. While CHECKS requests of any user run
    step 3, the owner's request gets 503 at once."""
    e = html.escape
    if not walkr_front.installed():
        return walkr_text(200, '<p>Walkr is not installed: the program <code>walkr-compare</code> is not on the '
                               'PATH of this server.</p>')
    foreign = foreign_page(handler)
    if foreign:
        return walkr_text(403, f'<p>{e(foreign)} So this server did not open the Walkr page.</p>', again=True)
    status, refused = check_peer(handler)
    if status == 503:
        return walkr_text(503, f'<p>{e(refused)}</p>', again=True)
    if refused:
        return walkr_text(403, f'<p>{e(refused)} This server gives the Walkr page only to its own user.</p>')
    if not OPEN_LOCK.acquire(timeout=walkr_front.OPEN_SECONDS):
        return walkr_text(503, '<p>An earlier start of the live Walkr server takes too long.</p>', again=True)
    try:
        if stale_record():
            log('walkr: refused: no proof that only the recorded Walkr server listens on the port of its record')
            return walkr_text(503, STALE_TEXT, again=True, shell=False)
        path = walkr_front.open_page(cwd=str(store_lib.state_dir()))
    except walkr_front.OpenFailed as error:
        # A fixed text of walkr_front and the exit code: no byte of the child goes to the page or to the log.
        log(f'walkr: no page address: {error.reason()}')
        return walkr_text(503, f'<p>Walkr is installed, but this server got no address of the Walkr page: '
                               f'{e(error.reason())}.</p>', again=True)
    finally:
        OPEN_LOCK.release()
    return Answer(303, b'', headers={'Location': path})


def foreign_page(handler):
    """The reason when the headers of this request show a page of another origin, else None.

    - `Sec-Fetch-Site`: absent, or one field with one of SITES, for a public request one of PUBLIC_SITES (case and
      spaces do not count). `cross-site`, an empty or combined value, an unknown value or two fields: refused. On the
      public origin `same-site` is refused too: a page on a sibling subdomain is not this server. A browser sends `cross-site` for a request that a
      page of another site starts. In the Servo source at the Sheprd pin (read, not seen on the wire), the web view
      of Sheprd sends `same-origin` for a click on a link of this server, and `cross-site` for an address that
      Sheprd opens or the user types (its request has an opaque origin).
    - An Origin or a Referer header must name an HTTP origin with a loopback name. A browser sends neither for a
      link on a page with `Referrer-Policy: no-referrer`, as the pages of this server. For a public request
      (public_of), an Origin must be the public origin and a Referer a page on it."""
    sites = [value.strip().lower() for value in handler.headers.get_all('Sec-Fetch-Site') or []]
    if sites == ['cross-site']:
        return ('The browser marks this request as one from another site. Servo, the web view of Sheprd, marks an '
                'address that you type or that Sheprd opens the same way.')
    public = public_of(handler)
    if sites and (len(sites) > 1 or sites[0] not in (PUBLIC_SITES if public else SITES)):
        return 'The Sec-Fetch-Site header of this request is not one valid value.'
    origins = handler.headers.get_all('Origin') or []
    referers = handler.headers.get_all('Referer') or []
    if public:
        if (len(origins) > 1 or origins and origins[0].strip().lower() != public
                or len(referers) > 1 or referers and not public_page(referers[0], public)):
            return 'This request comes from a page that is not on the public origin of this server.'
        return None
    if (len(origins) > 1 or origins and not walkr_front.loopback_origin(origins[0].strip().lower(), loopback_host)
            or len(referers) > 1 or referers and not loopback_page(referers[0])):
        return 'This request comes from a page that is not on a loopback origin.'
    return None


def public_of(handler):
    """The public origin when this request is a public request (Handler.route sets it), else None."""
    value = getattr(handler, 'public', None)
    return value if isinstance(value, str) else None


def public_page(value, public):
    """True when `value` is an address on the origin `public`, for example a Referer value."""
    try:
        address = urlsplit(value.strip().lower())
    except ValueError:
        return False
    return f'{address.scheme}://{address.netloc}' == public and not address.username


def own_origin(handler):
    """The origin of this server for this request: the public origin for a public request, https://<serve host> for
    a request of the serve host, else http://<Host>."""
    if handler.tailnet:
        return 'https://' + handler.tailnet[0]
    return public_of(handler) or 'http://' + handler.headers['Host'].strip().lower()


def check_peer(handler):
    """Share the bounded user check between the Walkr page, the Memory pass and archive writes."""
    if not CHECK_SLOTS.acquire(blocking=False):
        return 503, 'Too many requests are checking the local user now.'
    try:
        reason = peer_refusal(handler)
        return (403, reason) if reason else (200, None)
    finally:
        CHECK_SLOTS.release()


def peer_refusal(handler):
    """The reason when the client socket of this request is not provably of the user of this server, else None.

    On Linux the TCP tables name the user of each socket. The kernel adds the client socket of a connection to its
    tables before this server accepts it, so a retry would not help. No line can mean a closed client, a client in
    another network namespace, or a read that stopped at a limit of table_rows before the line; a line found before
    the stop counts. Another user, no line or a table that cannot be read: refused. Elsewhere, including macOS,
    this check adds no restriction. Local requests still need login, but another local user can get the public
    Walkr page when a public origin is configured."""
    if not local_sockets.LINUX:
        return None
    try:
        uid = local_sockets.peer_uid(handler.connection.getpeername(), handler.connection.getsockname())
    except OSError:  # the client is gone
        uid = None
    if uid == os.getuid():
        return None
    if uid is None:
        return 'This server found no user for the program of this request in the TCP tables of Linux.'
    return 'This request comes from a program of another user of this computer.'


def loopback_page(value):
    """True when `value` is an HTTP address with a loopback name and any port, for example a Referer value."""
    try:
        address = urlsplit(value.strip().lower())
    except ValueError:
        return False
    return address.scheme == 'http' and loopback_host(address.netloc)


# The rule of this guard: walkr-compare open runs only when the evidence is complete and unambiguous. Any doubt is a
# refusal with the fixed text STALE_TEXT, which names `servr walkr-url`. A refusal costs the owner one command in
# a shell; a wrong pass can send the agent token of the record to another process. So a partial table read, a
# listener of another process on the port, and a /health answer that does not fit the record are each a refusal.
def stale_record():
    """True unless the evidence shows that `walkr-compare open` sends the agent token of the Walkr record only to the
    recorded Walkr server. That command takes a record of its protocol as live when any program answers 200 on
    /health at the recorded port, and then sends the record token to that port (packages/walkr/src/local-server.js
    ensureServer, compare-cli.js request). A record outlives its server: the idle exit of Walkr leaves it in place,
    and another program can get its port later.

    - No record, or no program listens on its port: False. walkr-compare starts a new server, which writes its own
      record. A record that read_record does not take (not valid JSON, larger than RECORD_BYTES, a port or a PID that
      is not a positive int) counts as no record here, although Walkr can take some of them (a port as a string).
    - Linux: each listening socket on that port (listener_inodes: both families, each address) must be a socket of
      the recorded process (the inode of its line in the TCP tables, in /proc/<pid>/fd). A listener of any other
      process is a doubt, also one that cannot get the connection to 127.0.0.1 (an IPv6-only socket, another address,
      a socket bound to another interface): the tables show neither IPV6_V6ONLY nor the bound interface, so this
      check cannot tell them apart. Tables with no complete answer: True. The look at /proc/<pid>/fd is a snapshot,
      not a proof of the process that serves a request.
    - Other platforms (macOS): the standard library gives no such proof. /health must name the PID of the record and
      the protocol that the record leads to. A record of the protocol of walkr_front (walkr_front.current): /health
      must name that protocol; walkr-compare takes this record as live and sends its token. A record of another
      protocol: /health must name the same protocol as the record; walkr-compare sends that record's token to no
      program, it stops that server when its /health names the PID of the record and starts a new one
      (local-server.js stopOlderServer). /health is a claim of the listener, not a proof.
    The check and the run of walkr-compare are two steps: a program that takes the port between them is not seen."""
    record = walkr_front.read_record(protocol=True)
    if record is None:
        return False
    port, pid, protocol = record
    if local_sockets.LINUX:
        return local_sockets.listener_owner(port, pid) == 'unknown'
    try:
        socket.create_connection(('127.0.0.1', port), timeout=walkr_front.PROBE_SECONDS).close()
    except ConnectionRefusedError:
        return False
    except OSError:
        pass
    return not walkr_front.probe(port, pid, walkr_front.PROTOCOL if walkr_front.current(protocol) else protocol)


def memory_running(child):
    """True when the memory child (memory_front.Child) runs. A server made with no child (memory=None) has none."""
    return child is not None and child.running()


def healthz(handler, match):
    # The user ID lets the CLI tell its own server from the server of another user on the same port. The keys
    # status, service, pid and uid are read by the CLI; schema 2 adds the others. No value of the Walkr record goes
    # out: `walkr` holds only the word open or closed.
    data = {'status': 'ok', 'service': store_lib.SERVICE, 'pid': os.getpid(), 'uid': os.getuid(), 'schema': 2,
            'port': handler.server.server_port, 'modules': ['artifactr'],
            'pages': {'root': '/', 'artifactr': '/artifactr', 'travelr': '/travelr'},
            'events': {'path': events.PATH, 'version': events.VERSION}, 'login': {'path': '/login'}}
    if walkr_front.installed():
        data['modules'].append('walkr')
        data['pages']['walkr'] = '/walkr'
        data['walkr'] = {'socket': walkr_front.socket_state()}
    if memory_front.installed():
        data['modules'].append('memory')
        data['pages']['memory'] = memory_front.PREFIX + '/'
        data['memory'] = {'state': 'running' if memory_running(handler.server.memory) else 'stopped'}
    data['modules'].append('travelr')
    if phone_routes is not None:
        phone_routes.add_healthz(data)
    return Answer(200, json.dumps(data).encode('utf-8'), 'application/json')


def json_error(status, code, message):
    return Answer(status, json.dumps({'error': {'code': code, 'message': message}}).encode('utf-8'),
                  'application/json')


WRITE_PATH = re.compile(r'/api/(?P<action>archive|restore|delete|seen)/(?P<slug>.*)')


def invalid_constant(value):
    raise ValueError('A JSON number must be finite.')


def interrupted_answer(slug):
    """409 for a conditional write on an interrupted replacement (artifactr_store.ReplacementInterrupted). A retry
    gets the same answer: only a new replace of the slug repairs it."""
    return json_error(409, 'REPLACE_INTERRUPTED', 'An earlier replacement of this artifact did not end. Repair it '
                      f'in a shell with: artifactr upload FILE --replace {slug}')


def archive_write(handler, match):
    if handler.command != 'POST':
        return Answer(405, b'method not allowed\n', headers={'Allow': 'POST'})
    headers = handler.headers
    origin = own_origin(handler)
    if [v.strip().lower() for v in headers.get_all('Origin', [])] != [origin]:
        return json_error(403, 'FORBIDDEN', 'The origin must match this server.')
    if headers.get_all('Sec-Fetch-Site', []) not in ([], ['same-origin']):
        return json_error(403, 'FORBIDDEN', 'The request must come from the same origin.')
    if len(headers.get_all('Content-Type', [])) != 1 or headers.get_content_type() != 'application/json':
        return json_error(415, 'INVALID_REQUEST', 'The content type must be application/json.')
    lengths = headers.get_all('Content-Length', [])
    if ('Transfer-Encoding' in headers or len(lengths) != 1 or not re.fullmatch(r'[0-9]+', lengths[0])):
        return json_error(411, 'INVALID_REQUEST', 'The body needs one whole Content-Length.')
    length = lengths[0].lstrip('0') or '0'
    if len(length) > 4 or int(length) > 1024:
        return json_error(413, 'INVALID_REQUEST', 'The body is larger than 1024 bytes.')
    status, reason = check_peer(handler)
    if reason:
        return json_error(status, 'FORBIDDEN' if status == 403 else 'BUSY', reason)
    raw = handler.rfile.read(int(length))
    try:
        obj = json.loads(raw, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        obj = None
    if not isinstance(obj, dict) or len(raw) != int(length):
        return json_error(400, 'INVALID_REQUEST', 'The body must be a complete JSON object.')
    slug, action = match.group('slug', 'action')
    # Classic callers send {}. A version alone can match only a revision with no recorded move.
    expected = None
    if 'version' in obj or 'moveId' in obj:
        expected = obj.get('version'), obj.get('moveId', '')
    if action == 'seen':
        return seen_write(handler, slug, expected)
    if action == 'delete':
        return delete_write(handler, slug, expected)
    archive = action == 'archive'
    with handler.server.listing_lock:
        try:
            move = store_lib.set_archived(handler.server.store, slug, archive, expected)
            if move is None:
                return json_error(409, 'CHANGED', 'The artifact changed. Check it again.')
        except store_lib.ReplacementInterrupted:
            return interrupted_answer(slug)
        except store_lib.NotAnArtifact:
            return json_error(404, 'NOT_FOUND', 'The artifact does not exist.')
        except OSError:
            return json_error(500, 'STORE_ERROR', 'The server could not write the artifact facts.')
        handler.server.listed = None
        log(f'{action}: {slug}')
    data = {'slug': slug, 'archived': archive}
    if expected is not None:
        data['moveId'] = move
    return Answer(200, json.dumps(data).encode(), 'application/json')


def seen_write(handler, slug, expected):
    """Mark only the displayed live revision. The viewer and this write share the same per-user marks."""
    store = handler.server.store
    with handler.server.listing_lock:
        try:
            with store_lib.locked_artifact(store, slug) as (folder, meta):
                if store_lib.archived(meta):
                    return json_error(409, 'ARCHIVED', 'Only a live artifact can be marked as seen.')
                if not store_lib.matches_target(folder, meta, expected):
                    return json_error(409, 'CHANGED', 'The artifact changed. Check it again.')
                handler.server.seen.mark(request_user(handler), slug, [meta], store)
        except store_lib.ReplacementInterrupted:
            return interrupted_answer(slug)
        except store_lib.NotAnArtifact:
            return json_error(404, 'NOT_FOUND', 'The artifact does not exist.')
        except OSError:
            return json_error(500, 'STORE_ERROR', 'The server could not save the seen mark.')
    return Answer(200, json.dumps({'slug': slug}).encode(), 'application/json')


def delete_write(handler, slug, expected):
    """Delete one archived artifact as `artifactr delete` does. An artifact outside the archive gets 409 and stays,
    so a page delete needs an archive first. The event channel sees the slug leave the store: artifact.removed."""
    store = handler.server.store
    with handler.server.listing_lock:
        left = []
        try:
            with store_lib.locked_artifact(store, slug) as (folder, meta):
                if not store_lib.archived(meta):
                    return json_error(409, 'NOT_ARCHIVED', 'Only an archived artifact can be deleted here.')
                if not store_lib.matches_target(folder, meta, expected):
                    return json_error(409, 'CHANGED', 'The artifact changed. Check it again.')
                store_lib.delete_artifacts(store, [slug], lambda _, scratch: left.append(scratch))
        except store_lib.ReplacementInterrupted:
            return interrupted_answer(slug)
        except (store_lib.NotAnArtifact, FileNotFoundError, NotADirectoryError):
            return json_error(404, 'NOT_FOUND', 'The artifact does not exist.')
        except OSError:
            return json_error(500, 'STORE_ERROR', 'The server could not delete the artifact.')
        handler.server.listed = None
        log(f'delete: {slug}' + (f'; remove the scratch directory {left[0]} by hand' if left and left[0] else ''))
    return Answer(200, json.dumps({'slug': slug, 'deleted': True}).encode(), 'application/json')


def walkr_pass(handler):
    """Pass one request of walkr_front.PASSED to the live Walkr server and give its answer back. The pass adds one
    rule: an Origin header must be an HTTP origin with a loopback name. For a public request, an Origin must be the
    public origin, and a POST (a page write: seen, submit, expand, respond) needs exactly one Origin header with that value. The
    page token and the checks of the live server decide the rest."""
    origins = handler.headers.get_all('Origin') or []
    public = public_of(handler)
    if public:
        if [value.strip().lower() for value in origins] != [public] and (origins or handler.command == 'POST'):
            return json_error(403, 'FORBIDDEN', 'A page write of the public origin needs its Origin header.')
    elif len(origins) > 1 or origins and not walkr_front.loopback_origin(origins[0].strip().lower(), loopback_host):
        return json_error(403, 'FORBIDDEN', 'This request comes from a page that is not on a loopback origin.')
    headers = {}
    for name in walkr_front.FORWARD:
        value = handler.headers.get(name)
        if value is not None:
            # A value goes out as it came; a control character or a character outside Latin-1 cannot.
            if re.search(r'[\x00-\x08\x0a-\x1f\x7f]|[^\x00-\xff]', value):
                return json_error(400, 'INVALID_REQUEST', 'A request header holds a character that is not valid.')
            headers[name] = value
    body = b''
    if handler.command == 'POST':
        length = handler.headers.get('Content-Length')
        if handler.headers.get('Transfer-Encoding') or length is None or not re.fullmatch(r'[0-9]{1,10}', length):
            return json_error(411, 'INVALID_REQUEST', 'A request body needs a Content-Length.')
        if int(length) > walkr_front.BODY_BYTES:
            return json_error(413, 'INVALID_REQUEST', 'The request body is too large.')
        body = handler.rfile.read(int(length))
    try:
        status, back, data = walkr_front.forward(handler.command, handler.path, headers, body)
    except walkr_front.Closed:
        return json_error(503, 'WALKR_CLOSED', walkr_front.CLOSED_REASON)
    except TimeoutError:
        return json_error(504, 'WALKR_TIMEOUT', 'The live Walkr server did not answer in time.')
    except (OSError, ValueError):
        return json_error(502, 'WALKR_ANSWER', 'The live Walkr server gave no valid answer.')
    content_type = back.pop('content-type', 'application/octet-stream')
    return Answer(status, data, content_type, {name.title(): value for name, value in back.items()})


def memory_text(status, sentence):
    """The text page of the Memory section while the viewer cannot answer: one sentence that says why."""
    body = f'<p>{html.escape(sentence)}</p>\n<p><a href="/">Back to the root page</a></p>'
    return simple_page('Memory', body, status, section='memory')


def memory_pass(handler, raw):
    """Pass one request of memory_front.PASSED to the memory viewer and give its answer back. The viewer is a child
    process of this server on a loopback port; the pass adds the secret of this start. An Origin header must be an
    HTTP origin with a loopback name, as for the Walkr pass; for a public request, the public origin. While the viewer
    cannot run, the page gets one sentence that says what is missing, and each other path a JSON reason."""
    origins = handler.headers.get_all('Origin') or []
    public = public_of(handler)
    if public:
        if len(origins) > 1 or origins and origins[0].strip().lower() != public:
            return json_error(403, 'FORBIDDEN', 'This request comes from a page that is not on the public origin.')
    elif len(origins) > 1 or origins and not walkr_front.loopback_origin(origins[0].strip().lower(), loopback_host):
        return json_error(403, 'FORBIDDEN', 'This request comes from a page that is not on a loopback origin.')
    status, reason = check_peer(handler)
    if reason:
        if raw == memory_front.PREFIX + '/':
            return memory_text(status, reason)
        return json_error(status, 'FORBIDDEN' if status == 403 else 'BUSY', reason)
    headers = {}
    for name in memory_front.FORWARD:
        value = handler.headers.get(name)
        if value is not None:
            if re.search(r'[\x00-\x08\x0a-\x1f\x7f]|[^\x00-\xff]', value):
                return json_error(400, 'INVALID_REQUEST', 'A request header holds a character that is not valid.')
            headers[name] = value
    if public:
        # The viewer admits only a loopback Host, so the child gets the loopback address of this server. It gets no
        # Origin: public_route refuses the review write on the public origin, and the child refuses a review write
        # with no Origin too.
        headers['Host'] = f'127.0.0.1:{handler.server.server_port}'
        headers.pop('Origin', None)
    body = b''
    if handler.command == 'POST':
        length = handler.headers.get('Content-Length')
        if handler.headers.get('Transfer-Encoding') or length is None or not re.fullmatch(r'[0-9]{1,10}', length):
            return json_error(411, 'INVALID_REQUEST', 'A request body needs a Content-Length.')
        if int(length) > memory_front.BODY_BYTES:
            return json_error(413, 'INVALID_REQUEST', 'The request body is too large.')
        body = handler.rfile.read(int(length))
    child = handler.server.memory
    target = None if child is None else child.target()
    is_page = raw == memory_front.PREFIX + '/'
    if target is None:
        sentence = (memory_front.missing() or 'This server runs no memory viewer.') if child is None else child.why()
        # Not installed is a state of this computer, not an error of the request.
        return memory_text(200 if memory_front.missing() else 503, sentence) if is_page \
            else json_error(503, 'MEMORY_CLOSED', sentence)
    try:
        status, back, data = memory_front.forward(handler.command, raw, headers, body, *target)
    except memory_front.Closed:
        reason = 'The memory viewer does not answer. Load the page again in a moment.'
        return memory_text(503, reason) if is_page else json_error(503, 'MEMORY_CLOSED', reason)
    except TimeoutError:
        return json_error(504, 'MEMORY_TIMEOUT', 'The memory viewer did not answer in time.')
    except (OSError, ValueError):
        return json_error(502, 'MEMORY_ANSWER', 'The memory viewer gave no valid answer.')
    content_type = back.pop('content-type', 'application/octet-stream')
    if content_type.partition(';')[0].strip().lower() == 'text/html' and not back.get('content-security-policy'):
        back['content-security-policy'] = PAGE_POLICY
    return Answer(status, data, content_type, {name.title(): value for name, value in back.items()})


def memory_root(handler, match):
    """/memory: the page lives at /memory/, so that its relative addresses stay below the prefix. A path only: the
    port of this server stays, also through a tunnel."""
    return Answer(308, b'', headers={'Location': memory_front.PREFIX + '/'})


def artifact_policy(handler):
    """The policy of an artifact answer. Only a page of this server may frame an artifact. The policy names the
    admitted Host value and not 'self': the web view of Sheprd compares 'self' with the opaque origin of the
    sandboxed answer and then refuses the frame. A source cannot hold an IPv6 literal, so that host keeps 'self'. A
    public request names the public origin."""
    host = handler.headers.get('Host').strip().lower()
    parent = public_of(handler) or ("'self'" if host.startswith('[') else f'http://{host}')
    return f'sandbox {SANDBOX}; frame-ancestors {parent}'


def view_of(meta):
    """The VIEWS entry of the content type of `meta`, or None. A damaged meta.json can hold a list or an object
    there, which no dict lookup takes, so only a string is looked up."""
    content_type = meta.get('contentType') if meta else None
    return VIEWS.get(content_type) if isinstance(content_type, str) else None


def artifact(handler, match):
    slug = match.group('slug')
    # A slug that is not valid reads no file.
    if not store_lib.SLUG.fullmatch(slug):
        return text(404, 'not found')
    store = handler.server.store
    # A bare ?thumb is an old client's sandboxed document. Only a versioned request gets a picture.
    keys = parse_qs(urlsplit(handler.path).query, keep_blank_values=True).get('thumb')
    if keys and keys != ['']:
        data = store_lib.read_thumbnail(store, slug, keys[0]) if len(keys) == 1 else None
        if not data:
            return text(404, 'not found')
        # Keep the bytes for a year, but validate access and version even after a logout, archive or delete.
        # A render after an interrupted replace may have new bytes under the same metadata key.
        tag = f'"{hashlib.sha256(data).hexdigest()}"'
        headers = {'Cache-Control': 'private, max-age=31536000, no-cache', 'ETag': tag,
                   'Vary': f'Cookie, {login_lib.TOKEN_HEADER}, {AUTHENTIK_HEADER}',
                   'Content-Security-Policy': DOWNLOAD_POLICY}
        if handler.headers.get('If-None-Match') == tag:
            return Answer(304, b'', 'image/jpeg', headers)
        return Answer(200, data, 'image/jpeg', headers)
    meta = store_lib.read_meta(store, slug)
    view = view_of(meta)
    source = store_lib.read_member(store, slug, store_lib.SOURCE) if view else None
    if source is None:
        return text(404, 'not found')
    # The query `theme` counts only with one value of THEMES: no other text of the query goes into the page.
    themes = parse_qs(urlsplit(handler.path).query).get('theme', [])
    theme = themes[0] if len(themes) == 1 and themes[0] in THEMES else None
    return Answer(200, view[1](meta, source, theme), 'text/html; charset=utf-8',
                  {'Content-Security-Policy': artifact_policy(handler)})


# The policy of a download answer: the empty sandbox (no script, no same origin), so the stored HTML never runs as
# a page of the server origin, also when a browser shows it in place of the download.
DOWNLOAD_POLICY = "sandbox; default-src 'none'; frame-ancestors 'none'"
# The characters of a file name that RFC 5987 lets stand in `filename*` without a percent escape.
ATTR_CHARS = "!#$&+-.^_`|~"
# The Windows device names: a saved file with such a stem (any case, any extension) opens the device, not a file.
DEVICE_STEM = re.compile(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', re.IGNORECASE)


def disposition(meta, extension):
    """The Content-Disposition value of a download. The file name comes from an upload, so it is data: only its last
    path part, with no control or format character. `filename` holds only letters, digits, `.`, `-` and `_`; each
    other character, also a quote, becomes `_` there, and the whole name goes percent-encoded in `filename*` (RFC
    6266, RFC 5987), so a quote stays in it as `%22`. The spaces at both ends are removed before the check.
    A client may save the name with no dialog, so a name that starts with a dot, ends with a dot, or is longer than
    200 bytes in UTF-8 is not usable, and so is a name with a Windows device stem (DEVICE_STEM: the part before the
    first dot, with no trailing space).
    With no usable name: the slug and the extension of the content type."""
    name = meta.get('fileName') if isinstance(meta.get('fileName'), str) else ''
    name = re.split(r'[/\\]', name)[-1]
    name = ''.join(ch for ch in name if not unicodedata.category(ch).startswith('C'))
    name = name.strip()
    if (not name or name.startswith('.') or name.endswith(('.', ' ')) or len(name.encode('utf-8')) > 200
            or DEVICE_STEM.fullmatch(name.split('.', 1)[0].rstrip(' '))):
        name = meta['slug'] + extension
    plain = re.sub(r'[^A-Za-z0-9._-]', '_', name)
    if plain == name:
        return f'attachment; filename="{name}"'
    return f'attachment; filename="{plain}"; filename*=UTF-8\'\'{quote(name, safe=ATTR_CHARS)}'


def download(handler, match):
    """The stored source of an artifact, unchanged, as a file download. The route renders nothing."""
    slug = match.group('slug')
    # A slug that is not valid reads no file.
    if not store_lib.SLUG.fullmatch(slug):
        return text(404, 'not found')
    store = handler.server.store
    meta = store_lib.read_meta(store, slug)
    view = view_of(meta)
    source = store_lib.read_member(store, slug, store_lib.SOURCE) if view else None
    if source is None:
        return text(404, 'not found')
    return Answer(200, source, meta['contentType'],
                  {'Content-Disposition': disposition(meta, view[2]), 'Content-Security-Policy': DOWNLOAD_POLICY})


STATIC_HASH_CHARS = 16  # Also used by the Chatr service worker to check its offline copy against the ETag.
StaticFile = collections.namedtuple('StaticFile', 'body gzip_body digest')
# Match only the kit's script and stylesheet tags, never text in an artifact or an ordinary link.
STATIC_TAG = re.compile(r'(<(?:script|link)\b[^>]*?\s(?:src|href)=")/static/([\w./-]+)"')
# The first-party scripts use quoted absolute URLs or relative imports. Keep the retry query on a dynamic import.
SCRIPT_URL = re.compile(rb'(?<=["\x27`])((?:/static/|\.{1,2}/)[\w./-]+\.js)(\?|(?=["\x27`]))')


@cache
def static_files():
    """One snapshot for the process. Hash the served bytes, including the versions of dependencies, before gzip."""
    files = {}

    def load(name):
        if name not in STATIC or name in files:
            return files.get(name)
        files[name] = None  # A missing file or a cycle keeps an unversioned link that must revalidate.
        try:
            body = (WEB / name).read_bytes()
        except OSError:
            return None

        def dependency(match):
            spec = match[1].decode('ascii')
            if spec.startswith('/static/'):
                dep = posixpath.normpath(spec.removeprefix('/static/'))
            else:
                dep = posixpath.normpath(posixpath.join(posixpath.dirname(name), spec))
            entry = load(dep)
            if entry is None:
                return match[0]
            suffix = '&' if match[2] else ''
            return f'/static/{dep}?v={entry.digest[:STATIC_HASH_CHARS]}{suffix}'.encode('ascii')

        if name.endswith('.js') and not name.startswith('vendor/'):
            body = SCRIPT_URL.sub(dependency, body)
        digest = hashlib.sha256(body).hexdigest()
        compressed = None
        if len(body) >= GZIP_MIN_BYTES and compressible_type(STATIC[name]):
            candidate = gzip_bytes(body, STATIC_GZIP_LEVEL)
            if len(candidate) < len(body):
                compressed = candidate
        files[name] = StaticFile(body, compressed, digest)
        return files[name]

    for name in STATIC:
        load(name)
    return files


def static_url(name):
    entry = static_files().get(name)
    return f'/static/{name}?v={entry.digest[:STATIC_HASH_CHARS]}' if entry else f'/static/{name}'


def versioned_html(doc):
    return STATIC_TAG.sub(lambda m: m[1] + static_url(m[2]) + '"', doc)


def static(handler, match):
    """Only a request for the current content hash may reuse the answer without revalidation."""
    name = match.group('name')
    entry = static_files().get(name)
    if entry is None:
        return text(404, 'not found')
    body, gzip_body, digest = entry
    tag = f'"{digest}"'
    versions = parse_qs(urlsplit(handler.path).query, keep_blank_values=True).get('v')
    policy = 'public, max-age=31536000, immutable' if versions == [digest[:STATIC_HASH_CHARS]] else 'no-cache'
    headers = {'Cache-Control': policy, 'ETag': tag}
    if gzip_body is not None:
        add_vary(headers, 'Accept-Encoding')
    # The weak comparison of If-None-Match: a W/ prefix does not count.
    asked = [part.strip().removeprefix('W/') for part in (handler.headers.get('If-None-Match') or '').split(',')]
    if tag in asked or '*' in asked:
        return Answer(304, b'', STATIC[name], headers)
    return Answer(200, body, STATIC[name], headers, gzip_body=gzip_body)


# ---------------------------------------------------------------------------
# The admin login (login.py): the page /login, the logout and the check of each protected request
# ---------------------------------------------------------------------------
LOGIN_BODY = """\
<body>
""" + SKIP_LINK + """
<header class="band">
<span class="mark">""" + MARK_NAME + """</span>
<h1 class="page-name">Log in</h1>
<span class="band-end">""" + THEME_LIST + """</span>
</header>
<main class="plain" id="main" tabindex="-1">
{note}<form class="login" method="post" action="/login">
<input type="hidden" name="next" value="{next}">
<p><label for="username">User name <input id="username" name="user" value="admin" autocomplete="username" required></label></p>
<p><label for="current-password">Key <input id="current-password" name="key" type="password" autocomplete="current-password" required></label></p>
<p><button type="submit">Log in</button>
<button id="show-key" type="button" aria-controls="current-password" aria-pressed="false" hidden>Show key</button></p>
</form>
<script src="/static/login.js"></script>
<p>The key is in the password system that <code>servr login status</code> names. <code>servr login rotate</code>
makes a new key and ends each session.</p>
</main>
</body>
</html>
"""
# The logout page of the public origin: GET /logout shows it and changes no session; its form sends POST /logout.
LOGOUT_BODY = """\
<body>
""" + SKIP_LINK + """
<header class="band">
<span class="mark">""" + MARK_NAME + """</span>
<h1 class="page-name">Log out</h1>
<span class="band-end">""" + THEME_LIST + """</span>
</header>
<main class="plain" id="main" tabindex="-1">
{note}<form class="login" method="post" action="/logout">
<p><button type="submit">Log out</button></p>
</form>
</main>
</body>
</html>
"""
PROXY_LOGOUT_NOTE = ('<p class="note-text">Your Authentik login also signs you in to this server. This logout ends '
                     'only the session of this server: while the Authentik session lasts, each page opens with no '
                     'key. Sign out of Authentik to end both.</p>\n')
# The largest body of POST /login.
LOGIN_BYTES = 4096


def cookie_name(handler):
    """The name of the session cookie: it holds the port, because a browser sends a cookie of 127.0.0.1 to each port."""
    name = f'tenant_servr_{handler.server.server_port}'
    if public_of(handler):
        verifier = handler.server.logins.current()
        if verifier and verifier.get('hostCookie') is True:
            return '__Host-' + name
    return name


def session_id(handler):
    """The value of the session cookie of this server in the Cookie headers, or None. Spaces and tabs around a part do
    not count. A public request with the name of the cookie two times gets None: a cookie of another site of the same
    domain can carry that name too, so the choice of one value is not safe."""
    name = cookie_name(handler)
    values = [value for header in handler.headers.get_all('Cookie') or [] for key, eq, value in
              (part.strip(' \t').partition('=') for part in header.split(';')) if eq and key == name]
    if len(values) > 1 and public_of(handler):
        return None
    return next((value for value in values if re.fullmatch(r'[A-Za-z0-9_-]{20,100}', value)), None)


def set_cookie(handler, sid, seconds=login_lib.SESSION_SECONDS):
    # No Secure flag on loopback: the server speaks plain HTTP there. The public origin is https. On the public
    # origin the cookie is SameSite=Lax, so a link from another site (the Herdr app, a chat) opens a page with the live
    # session; each write still needs the exact Origin. On loopback it stays Strict.
    if public_of(handler):
        return f'{cookie_name(handler)}={sid}; HttpOnly; SameSite=Lax; Path=/; Max-Age={seconds}; Secure'
    return f'{cookie_name(handler)}={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={seconds}'


def safe_next(value):
    """A relative path of this server that starts with one `/`, else /artifactr."""
    if (not isinstance(value, str) or not re.fullmatch(r'/(?![/\\])[^\\\x00-\x20\x7f]*', value)
            or urlsplit(value).scheme or urlsplit(value).netloc):
        return '/artifactr'
    return value


def login_page(handler, status=200, note='', target='/artifactr', headers=None):
    e = html.escape
    note = f'<p class="note-text" role="alert">{e(note)}</p>\n' if note else ''
    body = PAGE_HEAD.format(title='Log in - ' + SERVER_NAME, scripts='') + LOGIN_BODY.format(note=note, next=e(target))
    # Referrer-Policy same-origin: with no-referrer, a browser sends `Origin: null` with the POST of the form.
    return Answer(status, versioned_html(body).encode('utf-8'), 'text/html; charset=utf-8',
                  {'Content-Security-Policy': LOGIN_POLICY, 'Referrer-Policy': 'same-origin', **(headers or {})})


def same_origin_refusal(handler, origin_needed):
    """The reason when the headers name another site, else None: the checks of the archive writes. With
    `origin_needed`, exactly one Origin header is required; else an absent Origin passes, and so does
    `Sec-Fetch-Site: none` (an address that the user typed)."""
    origin = own_origin(handler)
    origins = [v.strip().lower() for v in handler.headers.get_all('Origin', [])]
    if origins != [origin] and (origin_needed or origins):
        return 'The origin must match this server.'
    sites = [v.strip().lower() for v in handler.headers.get_all('Sec-Fetch-Site', [])]
    if sites not in ([], ['same-origin']) + (() if origin_needed else (['none'],)):
        return 'The request must come from the same origin.'
    return None


def login_route(handler):
    """GET /login: the form, or a redirect for a live session. POST /login: the check of the user name and the key."""
    logins = handler.server.logins
    if handler.command in ('GET', 'HEAD'):
        targets = parse_qs(urlsplit(handler.path).query).get('next', [])
        target = safe_next(targets[0] if len(targets) == 1 else None)
        if handler.proxy_user or logins.session(session_id(handler))[0]:
            return Answer(303, b'', headers={'Location': target})
        if logins.current() is None:
            return login_page(handler, 503, 'This server has no login key. Run servr start or servr login '
                                            'rotate in a shell.', target)
        return login_page(handler, target=target)
    if handler.command != 'POST':
        return Answer(405, b'method not allowed\n', headers={'Allow': 'GET, HEAD, POST'})
    refused = same_origin_refusal(handler, origin_needed=True)
    if refused:
        return text(403, 'forbidden: ' + refused)
    lengths = handler.headers.get_all('Content-Length', [])
    if ('Transfer-Encoding' in handler.headers or len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,5}', lengths[0])
            or int(lengths[0]) > LOGIN_BYTES):
        return text(413 if lengths and lengths[0].isdigit() else 411, 'the login form needs a small, whole body')
    if handler.headers.get_content_type() != 'application/x-www-form-urlencoded':
        return text(415, 'the login form is application/x-www-form-urlencoded')
    raw = handler.rfile.read(int(lengths[0]))
    wait = logins.retry_after()
    if wait:
        return login_page(handler, 429, f'Too many failed logins. Wait {wait} seconds, then try again.',
                          headers={'Retry-After': str(wait)})
    try:
        fields = parse_qs(raw.decode('utf-8'), keep_blank_values=True, max_num_fields=8)
    except (UnicodeDecodeError, ValueError):
        fields = {}
    one = {name: values[0] for name, values in fields.items() if len(values) == 1}
    target = safe_next(one.get('next'))
    if logins.current() is None:
        return login_page(handler, 503, 'This server has no login key. Run servr login rotate in a shell.',
                          target)
    # login() checks the lock time again in the same locked step as the key check and the failure count.
    sid, wait = logins.login(one.get('user', ''), one.get('key', ''))
    if wait:
        return login_page(handler, 429, f'Too many failed logins. Wait {wait} seconds, then try again.',
                          headers={'Retry-After': str(wait)})
    if sid is None:
        log('login: refused')
        return login_page(handler, 401, 'The user name or the key is not right.', target)
    log('login: a new session')
    return Answer(303, b'', headers={'Location': target, 'Set-Cookie': set_cookie(handler, sid)})


def logout_route(handler):
    """GET /logout on loopback: end the session of the cookie and go to /login. On the public origin, the cookie is
    SameSite=Lax, so a link of another site carries it: there GET /logout only shows a form, and POST /logout with
    exactly the public Origin ends the session."""
    public = public_of(handler)
    if handler.command == 'POST' and public:
        refused = same_origin_refusal(handler, origin_needed=True)
    elif handler.command not in ('GET', 'HEAD'):
        return Answer(405, b'method not allowed\n', headers={'Allow': 'GET, HEAD, POST' if public else 'GET, HEAD'})
    elif public:
        note = PROXY_LOGOUT_NOTE if handler.proxy_user else ''
        body = PAGE_HEAD.format(title='Log out - ' + SERVER_NAME, scripts='') + LOGOUT_BODY.format(note=note)
        # Referrer-Policy same-origin: with no-referrer, a browser sends `Origin: null` with the POST of the form.
        return Answer(200, versioned_html(body).encode('utf-8'), 'text/html; charset=utf-8',
                      {'Content-Security-Policy': LOGIN_POLICY, 'Referrer-Policy': 'same-origin'})
    else:
        refused = same_origin_refusal(handler, origin_needed=False)
        # A link in a framed Compare option has the origin of this server. Only a top-level navigation (the Log out
        # link of the band, or an address that the user typed) ends the session; a client with no such header passes.
        dests = [v.strip().lower() for v in handler.headers.get_all('Sec-Fetch-Dest', [])]
        if not refused and dests not in ([], ['document']):
            refused = 'The logout must be a top-level navigation.'
    if refused:
        return text(403, 'forbidden: ' + refused)
    sid = session_id(handler)
    if sid:
        handler.server.logins.logout(sid)
    headers = {'Location': '/login', 'Set-Cookie': set_cookie(handler, 'none', 0)}
    if handler.command in ('GET', 'POST'):
        headers['Clear-Site-Data'] = '"cache"'
    return Answer(303, b'', headers=headers)


def open_path(path):
    """The paths outside the login: /healthz (the CLI asks it before it knows the program on the port) and the kit
    files of /static/ and /_app/ (no user data; a sandboxed frame has an opaque origin and sends no cookie)."""
    return path == '/healthz' or path.startswith(('/static/', '/_app/'))


def page_request(handler, path, raw):
    """True for a request of a page, which gets a redirect to /login; False for a JSON, download, write, WebSocket or
    pass request, which gets 401."""
    if (handler.command not in ('GET', 'HEAD')
            or path.startswith(('/api/', '/a/', '/d/'))
            or (phone_routes is not None and phone_routes.is_non_page(path))):
        return False
    if walkr_front.listed(handler.command, handler.path):
        return walkr_front.PAGE.fullmatch(handler.path) is not None
    if memory_front.listed(handler.command, raw):
        return raw == memory_front.PREFIX + '/'
    return True


def live_session(handler):
    """True when the request carries a live admin session or an allowed Authentik login of the public origin
    (proxy_login); sets handler.has_session and, on renewal, handler.cookie."""
    if handler.proxy_user:
        handler.has_session = True
        return True
    live, renewed = handler.server.logins.session(session_id(handler))
    if live:
        handler.has_session = True
        if renewed:
            handler.cookie = set_cookie(handler, renewed)
    return live


def login_refusal(handler, path, raw):
    """None when the request carries the local CLI token or a live session, else the answer: 303 to /login for a
    page, 401 with no data for each other request. A wrong CLI token is 401 also with a session. A public request
    never counts as a local client: a CLI token there is 401."""
    tokens = handler.headers.get_all(login_lib.TOKEN_HEADER) or []
    if tokens and public_of(handler):
        return json_error(401, 'UNAUTHORIZED', 'The local token is not valid on the public origin.')
    if tokens:
        # An empty token of the server (before main writes the token file) passes nothing.
        expected = handler.server.cli_token.encode('ascii')
        if len(tokens) == 1 and expected and hmac.compare_digest(tokens[0].strip().encode('utf-8', 'replace'),
                                                                 expected):
            return None
        return json_error(401, 'UNAUTHORIZED', 'The local token is not the one of this server run.')
    if live_session(handler):
        return None
    if page_request(handler, path, raw):
        return Answer(303, b'', headers={'Location': '/login?next=' + quote(handler.path, safe='/')})
    return json_error(401, 'UNAUTHORIZED', 'Log in on /login first.')


def api_login(handler, match):
    """The generation of the verifier that this server uses, for `servr status` and `servr login status`."""
    return Answer(200, json.dumps({'generation': handler.server.logins.generation()}).encode(), 'application/json')


ROUTES = (
    (re.compile(r'/'), root),
    (re.compile(r'/artifactr'), index),
    (re.compile(r'/artifactr/archive'), archive_page),
    (re.compile(r'/browse/?'), browse),
    (re.compile(r'/walkr'), walkr_page),
    (re.compile(r'/memory'), memory_root),
    (re.compile(r'/travelr(?P<rest>/[A-Za-z0-9_.~/%-]*)?'), travelr),
    (re.compile(r'/_app/(?P<name>[A-Za-z0-9_./-]+)'), app_file),
    (re.compile(r'/configuratr'), configuratr),
    (re.compile(r'/healthz'), healthz),
    (re.compile(r'/a/(?P<slug>[^/]*)'), artifact),
    (re.compile(r'/v/(?P<slug>[^/]*)'), viewer),
    (re.compile(r'/d/(?P<slug>[^/]*)'), download),
    (re.compile(r'/api/state(?:/(?P<slug>[^/]*))?'), api_state),
    (re.compile(r'/api/login'), api_login),
    (re.compile(r'/static/(?P<name>[A-Za-z0-9_./-]+)'), static),
    (re.compile(r'/api/v1/session'), api_session),
    (re.compile(r'/api/v1/band/counts'), band_counts_read),
    (re.compile(r'/api/v1/travelr/summary'), travelr_summary),
    (re.compile(r'/api/v1/travelr/sessions'), travelr_sessions),
    (re.compile(r'/api/v1/travelr/repos/(?P<name>[^/]+)'), travelr_repo),
    (re.compile(r'/api/v1/travelr/initiatives/(?P<id>[^/]+)'), travelr_initiative),
    (re.compile(r'/api/v1/travelr/stale-issues'), travelr_stale_issues),
    (re.compile(r'/api/v1/travelr/proposals'), travelr_proposals),
    (re.compile(r'/api/v1/artifactr/items'), artifactr_items),
    (re.compile(r'/api/v1/artifactr/changes'), artifactr_changes),
    (re.compile(r'/api/v1/configuratr/inventory'), configuratr_inventory),
    (re.compile(r'/api/v1/configuratr/explanations/(?P<id>[^/]+)'), configuratr_explanation),
) + (phone_routes.ROUTES if phone_routes is not None else ())
# The JSON reads below /api/v1/ (packages/servr/api/openapi.json) and the pages that each one serves. A read has the
# address and sign-in rules of its pages: it joins PUBLIC_ROUTES and TAILNET_ROUTES when one of its pages is in them.
# As each path below /api/, a read with no sign-in answers 401, not the redirect to /login. A new page adds itself to
# the tuple of a read that it uses.
API_PAGES = {
    api_session: (travelr, index, archive_page, configuratr)
    + ((phone_routes.chat_list,) if phone_routes is not None else ()),
    # The band of each page but the Chatr pages: the serve host draws no band, so the read stays off it.
    band_counts_read: (root, index, archive_page, viewer, walkr_page, memory_root, travelr, configuratr),
    travelr_summary: (travelr,),
    travelr_sessions: (travelr,),
    travelr_repo: (travelr,),
    travelr_initiative: (travelr,),
    travelr_stale_issues: (travelr,),
    travelr_proposals: (travelr,),
    artifactr_items: (index, archive_page),
    artifactr_changes: (index, archive_page),
    configuratr_inventory: (configuratr,),
    configuratr_explanation: (configuratr,),
}
if phone_routes is not None:
    API_PAGES[phone_routes.chat_terminals] = (phone_routes.chat_list,)
# The routes of ROUTES that a public request reaches (public_route). Each other route, also a new one, answers 404 to
# it: /healthz holds the facts of the process for the CLI, /api/login the verifier generation for the CLI, and the
# screen/PWA routes, /chat/rail/ws and /chat/queue stay on loopback and tailnetServeHost only.
PUBLIC_ROUTES = frozenset((root, index, archive_page, browse, walkr_page, memory_root, travelr, configuratr,
                           artifact, viewer, download, api_state, static, app_file))
if phone_routes is not None:
    PUBLIC_ROUTES |= phone_routes.PUBLIC_ROUTES
PUBLIC_ROUTES |= {read for read, served in API_PAGES.items() if any(page in PUBLIC_ROUTES for page in served)}


# ---------------------------------------------------------------------------
# Admission and the request handler
# ---------------------------------------------------------------------------
def loopback_host(value):
    """True when the host name of a Host header value is a loopback name, with no port or a port up to 65535."""
    value = (value or '').strip().lower()
    if value.startswith('['):
        name, bracket, rest = value.partition(']')
        if not bracket:
            return False
        name += ']'
    else:
        name, colon, port = value.partition(':')
        rest = ':' + port if colon else ''
    if rest and not (re.fullmatch(r':[0-9]{1,5}', rest) and int(rest[1:]) <= 65535):
        return False
    return name in LOOPBACK_NAMES


def admitted(handler):
    """LOCAL for a loopback TCP peer and one Host header with a loopback name. PUBLIC for a loopback TCP peer and one
    Host header equal to the host of the public origin of the server (the key publicOrigin or the old key
    walkrPublicOrigin: the name, and the port when the origin names one; no port for 443), unless tailnetServeHost
    names the same host (conflict: refused). TAILNET only on the Unix socket (UnixHandler), for one Host header and one
    X-Forwarded-Host header equal to the serve host of tailnet_config, which it sets in handler.tailnet;
    tailnet_admission then checks the login. `tailscale serve` sends `Host: localhost` to a Unix backend and the host
    of the browser in X-Forwarded-Host, which it overwrites. Only the Unix path reads X-Forwarded-Host. The TCP
    listener refuses the serve host. None for each other request. This stops DNS rebinding."""
    hosts = handler.headers.get_all('Host') or []
    if isinstance(handler, UnixHandler):
        forwarded = handler.headers.get_all('X-Forwarded-Host') or []
        tailnet = tailnet_config(handler.server) if len(hosts) == len(forwarded) == 1 else None
        if tailnet and forwarded[0].strip().lower() == tailnet[0]:
            handler.tailnet = tailnet
            return TAILNET
        return None
    try:
        peer = ipaddress.ip_address(handler.client_address[0])
    except ValueError:
        return None
    peer = getattr(peer, 'ipv4_mapped', None) or peer
    if not peer.is_loopback or len(hosts) != 1:
        return None
    if loopback_host(hosts[0]):
        return LOCAL
    host = hosts[0].strip().lower()
    public = getattr(handler.server, 'public', None)
    conflict = tailnet_read(handler.server)[1]
    if public and host == public.removeprefix('https://'):
        return None if conflict else PUBLIC
    return None


LOCAL, PUBLIC, TAILNET = 'local', 'public', 'tailnet'
# The header that `tailscale serve` sets to the login of the tailnet user of a request. Serve removes such a header
# that the client sends. Only the Unix socket (mode 0600, in the state folder) admits it, so a process of another user
# cannot send it; a process of the owner can: the accepted risk R1 of the README.
TAILNET_LOGIN_HEADER = 'Tailscale-User-Login'
# The routes that the serve host reaches: the Chatr pages, their sockets, screen snapshots, PWA assets, push routes,
# the open queue and kit files: /static/ and the build files of the app (/_app/, no user data), the JSON list and hello
# reads of the native app (/chat/api/), and the reads of API_PAGES of the Chatr pages.
if phone_routes is not None:
    TAILNET_ROUTES = frozenset((static, app_file)) | phone_routes.TAILNET_ROUTES
    TAILNET_ROUTES |= {read for read, served in API_PAGES.items() if any(page in TAILNET_ROUTES for page in served)}
else:
    TAILNET_ROUTES = frozenset()


def read_config_object():
    """The configuration JSON object from config_path(), or None when the file is absent, unreadable or not a JSON
    object."""
    try:
        data = json.loads(store_lib.config_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _tailnet_read(server):
    public = getattr(server, 'public', None)
    public_host = public.removeprefix('https://') if public else None
    data = read_config_object()
    if data is None:
        return None, bool(public_host and getattr(server, 'tailnet_conflict_host', None) == public_host)
    if store_lib.tailnet_conflict(data, public):
        if server is not None:
            server.tailnet_conflict_host = public_host
        return None, True
    raw_host = data.get(store_lib.TAILNET_HOST_KEY)
    if raw_host is not None and not isinstance(raw_host, str):
        return None, bool(public_host and getattr(server, 'tailnet_conflict_host', None) == public_host)
    if server is not None:
        server.tailnet_conflict_host = None
    try:
        return store_lib.tailnet_of(data), False
    except store_lib.ConfigError:
        return None, False


def tailnet_read(server):
    """(tailnet, conflict): tailnet is (serve host, owner login) or None; conflict is True when tailnetServeHost
    names the host of `server.public` (both fail closed for that host). A config read failure (absent, unreadable or
    malformed file) keeps the last known conflict host blocked until a valid read clears it."""
    lock = getattr(server, 'tailnet_lock', None)
    if lock is not None:
        with lock:
            return _tailnet_read(server)
    return _tailnet_read(server)


def tailnet_config(server):
    """(serve host, owner login) of the keys tailnetServeHost and tailnetOwnerLogin, read from the config at each
    call, or None: no keys, a file or a value that is not valid, or a serve host equal to the host of the public
    origin (fail closed)."""
    return tailnet_read(server)[0]


def tailnet_admission(handler, path):
    """None when a request of the serve host passes: exactly one Tailscale-User-Login header equal to the owner
    login, and a route of TAILNET_ROUTES. Else the refusal: 403 for the login, 404 for the route. No answer of the
    serve host is a login page or a redirect to it."""
    if (handler.headers.get_all(TAILNET_LOGIN_HEADER) or []) != [handler.tailnet[1]]:
        return text(403, 'forbidden: only the owner login of tailscale serve')
    route = next((route for pattern, route in ROUTES if pattern.fullmatch(path)), None)
    return None if route in TAILNET_ROUTES else not_found()


# The header in which the reverse proxy sends the user name of its Authentik login (forward_auth with copy_headers).
# Only a public request on the TCP port reads it (proxy_login); the proxy removes such a header that the client sends.
AUTHENTIK_HEADER = 'X-Authentik-Username'


def public_users():
    """The allowed user names of the key publicAuthentikUsers, read from the config at each call, or None: no key, a
    file or a value that is not valid."""
    data = read_config_object()
    try:
        return store_lib.public_users_of(data) if data is not None else None
    except store_lib.ConfigError:
        return None


def proxy_login(handler):
    """The user name when the Authentik login of the reverse proxy counts as the login of this server, else None, and
    the request needs the session cookie as before. Call it only for a public request (admitted): a loopback TCP peer
    and one Host header equal to the public host. It also needs all of these: the key publicOrigin (the whole server),
    exactly one X-Authentik-Username header, its value in the key publicAuthentikUsers, and a client socket of the user
    of this server (tunnel_peer). The SSH forward of the proxy logs in as that user, so its sshd opens that socket. The
    socket of the serve host never reads the header."""
    if isinstance(handler, UnixHandler) or not handler.server.public_site:
        return None
    names = handler.headers.get_all(AUTHENTIK_HEADER) or []
    if len(names) != 1:
        return None
    users = public_users()
    if not (users and names[0] in users):
        return None
    return names[0] if tunnel_peer(handler) else None


def tunnel_peer(handler):
    """True when the TCP tables of Linux name the user of this server for the client socket of this connection, in the
    state ESTABLISHED. The answer holds for the whole connection, because a socket keeps its user: one table read for
    each connection. Not Linux, no line, a table that cannot be read or a closed client: False. There is no slot of
    CHECK_SLOTS here: a page of many parts would get the login form for a part with no free slot."""
    if handler.peer_uid is None:
        uid = None
        if local_sockets.LINUX:
            try:
                uid = local_sockets.peer_uid(handler.connection.getpeername(), handler.connection.getsockname(),
                                             established=True)
            except OSError:  # the client is gone
                uid = None
        handler.peer_uid = -1 if uid is None else uid
    return handler.peer_uid == os.getuid()


def walkr_open(handler, path):
    """True for the public requests outside the servr login: GET /walkr and the pass list of the Walkr page. The login
    of the proxy guards them, the pass paths hold the page secret, and /walkr only redirects to the page."""
    return handler.command == 'GET' and path == '/walkr' or walkr_front.listed(handler.command, handler.path)


def public_route(handler, path, raw):
    """True for the requests that a public request reaches. With the key publicOrigin (the whole server): /login,
    /logout, the routes of PUBLIC_ROUTES, the Artifactr writes, the reads of the Memory pass (not its
    review write) and the pass list of the Walkr page. With only the old key walkrPublicOrigin: GET /walkr and the
    pass list of the Walkr page. Each other request answers 404 with no data: the event channel, /healthz, /api/login,
    the Memory review write and a route that a later version adds."""
    if walkr_open(handler, path):
        return True
    if not handler.server.public_site:
        return False
    if path in ('/login', '/logout') or WRITE_PATH.fullmatch(path):
        return True
    if handler.command == 'GET' and memory_front.listed(handler.command, raw):
        return True
    route = next((route for pattern, route in ROUTES if pattern.fullmatch(path)), None)
    return route in PUBLIC_ROUTES


class Handler(http.server.BaseHTTPRequestHandler):
    # HTTP/1.1 keeps the connection open for the next request. Each answer has a Content-Length (send)
    # or closes the connection (close_connection: a stream, a WebSocket, a request with a body).
    protocol_version = 'HTTP/1.1'
    # The socket timeout of each read: it also ends an idle keep-alive connection after 30 s.
    timeout = 30
    # TCP_NODELAY (StreamRequestHandler.setup): the body does not wait for the ACK of the headers. UnixHandler: off.
    disable_nagle_algorithm = True
    # The public origin for a public request (admitted), else None.
    public = None
    # The Set-Cookie value that renews the session cookie of this answer, else None.
    cookie = None
    # True when this request already proved a live admin session (not only the local CLI token).
    has_session = False
    # (serve host, owner login) for a request of the serve host (admitted), else None.
    tailnet = None
    # The allowed Authentik user name of a public request (proxy_login), else None.
    proxy_user = None
    # The user ID of the client socket of this connection (tunnel_peer): None before the first read, -1 for no answer.
    peer_uid = None

    def version_string(self):
        return store_lib.SERVICE

    def log_error(self, format, *args):
        # The timeout of an idle keep-alive connection is its normal end, not an error.
        if format.startswith('Request timed out'):
            return
        super().log_error(format, *args)

    def log_message(self, format, *args):
        # The path of the Compare page and of its frames holds the page secret: the log never holds it.
        log(walkr_front.mask(self.address_string() + ' ' + format % args))

    def send(self, answer, body=True):
        self.send_response(answer.status)
        headers = {**COMMON_HEADERS, 'Content-Type': answer.content_type, **answer.headers}
        media = answer.content_type.partition(';')[0].strip().lower()
        path = self.path.partition('?')[0]
        if media == 'text/html':
            headers.update(HTML_HEADERS)
            if path.startswith('/a/'):
                # A top-level artifact keeps the browser defaults for media and fullscreen.
                del headers['Permissions-Policy']
        # Sandboxed frames have opaque origins. Even errors under /a/ and /static/ must stay readable there.
        if not path.startswith(('/a/', '/static/')) and (
                media == 'application/json' or path.startswith(('/api/', '/chat/api/', '/chat/push/',
                                                               '/memory/api/', '/_walkr/compare/api/',
                                                               '/_walkr/feedback/api/'))):
            headers['Cross-Origin-Resource-Policy'] = 'same-origin'
        wire_body = encode_answer(answer, headers, self.headers)
        if self.cookie and 'Set-Cookie' not in headers:
            headers['Set-Cookie'] = self.cookie
            headers['Cache-Control'] = 'no-store'
        # A 304 has no body, and its Content-Length would have to be the length of the full answer: send none.
        if answer.status != 304:
            headers['Content-Length'] = str(len(wire_body))
        # A request with a body: the route may not have read all of it, and the rest would be read as the next
        # request. The connection closes after this answer (send_header sets close_connection). Each Content-Length
        # counts: two of them (0 and then 5) would hide the body behind the first one.
        lengths = self.headers.get_all('Content-Length') or []
        if len(lengths) > 1 or any(value.strip() != '0' for value in lengths) or 'Transfer-Encoding' in self.headers:
            headers['Connection'] = 'close'
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(wire_body)

    def route(self):
        self.public = None
        self.cookie = None
        self.has_session = False
        self.tailnet = None
        self.proxy_user = None
        kind = admitted(self)
        if kind is None:
            return text(403, 'forbidden: only a loopback peer with Host 127.0.0.1, localhost or [::1]')
        # Set for each request, so that a later request on the same connection never keeps the value of one before.
        self.public = self.server.public if kind == PUBLIC else None
        self.proxy_user = proxy_login(self) if kind == PUBLIC else None
        # BaseHTTPRequestHandler folds leading slashes in self.path. Match and pass the original target.
        raw_target = self.requestline.split()[1]
        path = self.path.split('?', 1)[0].split('#', 1)[0]
        # Before each route: a public request reaches only public_route, so a new route stays closed to it.
        if kind == PUBLIC and not public_route(self, path, raw_target):
            return not_found()
        # The serve host: the owner login of tailscale serve is the session, with no cookie, for the Chatr pages
        # only. No other check of the login runs for it.
        if kind == TAILNET:
            if phone_routes is None:
                return not_found()
            return phone_routes.handle_tailnet(self, path, raw_target)
        # The event channel of the Herdr app: the exact path, with no query. It writes its own answer.
        if self.path == events.PATH:
            return self.events()
        # The login: each request but the open paths needs a session (or, for a local request, the CLI token). On
        # the public origin, GET /walkr and the pass list of the Walkr page keep their rule of before (walkr_open).
        # The check comes before the passes.
        if path == '/login':
            return login_route(self)
        if path == '/logout':
            return logout_route(self)
        if not open_path(path) and not (kind == PUBLIC and walkr_open(self, path)):
            refused = login_refusal(self, path, raw_target)
            if refused:
                return refused
        # The raw path: a path with a query or a fragment is not in the list.
        if walkr_front.listed(self.command, self.path):
            return walkr_pass(self)
        if memory_front.listed(self.command, raw_target):
            return memory_pass(self, raw_target)
        write = WRITE_PATH.fullmatch(path)
        if write:
            return archive_write(self, write)
        if phone_routes is not None:
            phone_post = phone_routes.handle_post(self, path)
            if phone_post is not None:
                return phone_post
        if path in CONFIGURATR_WRITES:
            return configuratr_write_route(self, CONFIGURATR_WRITES[path])
        if self.command not in ('GET', 'HEAD'):
            return Answer(405, b'method not allowed\n', headers={'Allow': 'GET, HEAD'})
        for pattern, handler in ROUTES:
            match = pattern.fullmatch(path)
            if match:
                return handler(self, match)
        return not_found()

    def events(self):
        """The event channel (events.py): a refusal as JSON, or the stream. The stream is the whole answer of this
        request, so this method then returns None and answer() sends nothing more."""
        if self.command != 'GET':
            return Answer(405, b'method not allowed\n', headers={'Allow': 'GET'})
        refused = events.refusal(self.headers, self.server.hub.token)
        if refused:
            status, code, message = refused
            answer = json_error(status, code, message)
            if status == 401:
                answer.headers['WWW-Authenticate'] = 'Bearer'
            return answer
        if not events.stream(self, self.server.hub):
            return json_error(503, 'BUSY', f'{events.CLIENTS} clients are connected to the event channel.')
        return None

    def answer(self):
        try:
            result = self.route()
        except Exception as error:  # one failed request must not stop the server
            log(walkr_front.mask(f'error: {type(error).__name__}: {error}'))
            result = text(500, 'server error')
        if result is None:
            # The route wrote its own answer (an event stream, a WebSocket): the connection ends with it.
            self.close_connection = True
        else:
            app_version(self, result)
            self.send(result, body=self.command != 'HEAD')
            if result.status >= 400:
                self.discard_body()

    def discard_body(self):
        """After a refusal to a request with a body: close the write side and read what the client still sends, up
        to DISCARD_BYTES and DISCARD_SECONDS. A refusal comes before the route reads the body; a close with the body
        unread gives the client EPIPE (Unix socket) or a reset (TCP) in place of the answer."""
        if 'Content-Length' not in self.headers and 'Transfer-Encoding' not in self.headers:
            return
        self.close_connection = True
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + DISCARD_SECONDS
            left = DISCARD_BYTES
            while left > 0:
                wait = deadline - time.monotonic()
                if wait <= 0:
                    break
                self.connection.settimeout(wait)
                chunk = self.rfile.read1(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass

    def __getattr__(self, name):
        # BaseHTTPRequestHandler looks up do_<METHOD>; each method goes through the same route checks.
        if name.startswith('do_'):
            return self.answer
        raise AttributeError(name)


class QuietDrops:
    """A client that closes its connection early gives one short log line, not a traceback. Other errors keep the
    traceback of socketserver."""

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, (BrokenPipeError, ConnectionResetError)):
            peer = client_address[0] if isinstance(client_address, tuple) and client_address else 'unix'
            log(f'the client {peer} closed the connection early ({type(error).__name__})')
        else:
            super().handle_error(request, client_address)


class Server(QuietDrops, http.server.ThreadingHTTPServer):
    daemon_threads = True
    # A burst of parallel connects overflows the default backlog of 5: the kernel drops the SYN, and the client
    # retries it after 1 s. The same queue as UnixServer.
    request_queue_size = 128

    def __init__(self, port, store, hub=None, memory=None, public=None, logins=None, cli_token='', public_site=True,
                 tailnet_conflict=None, rail=None, rail_host_name=None, app_pages=()):
        self.store = str(store)
        # The admin login (login.Logins) and the local CLI token of this run.
        self.logins = logins
        self.cli_token = cli_token
        # The public origin (admitted), or None. public_site: True for the key publicOrigin (the whole server), False
        # for the old key walkrPublicOrigin (the Walkr page only).
        self.public = public
        self.public_site = public_site
        # The last known conflicting serve host (tailnet_read), kept blocked across config read errors.
        self.tailnet_lock = threading.Lock()
        self.tailnet_conflict_host = tailnet_conflict
        # The event channel (events.py) and the child process of the Memory section (memory_front.py).
        self.hub = hub
        self.memory = memory
        # The optional phone state (chat sockets, terminals, screens, devices, push, queue and owner rail).
        self.rail = rail
        # The label of the producer host on each owner row (config key ownerRailHostName), or None.
        self.rail_host_name = rail_host_name
        if phone_routes is not None:
            phone_routes.init_server(self)
        # The last read of the store (see listing).
        self.listing_lock = threading.Lock()
        self.listed = None
        self.listing_states = collections.OrderedDict()
        # The counts of the badges of the band (band_counts.py): the seen marks of the artifacts in the state folder,
        # and the last read of the Walkr session records.
        self.seen = band_counts.SeenMarks(store_lib.state_dir() / band_counts.SEEN_FILE)
        self.walkr_waiting = band_counts.WalkrWaiting(installed=walkr_front.installed)
        # The last inventory of the kit for the Configuratr page (configuratr_page.Inventory).
        self.configuratr = configuratr_page.Inventory()
        # Prepare the static snapshot before serving the first page.
        static_files()
        self.module_graph = build_module_graph(WEB)
        # The built SvelteKit app shell (optional, enabled per section by config key `appPages`).
        # A client-side navigation from another section to the index keeps the shell's initial policy.
        app_policy = INDEX_POLICY if 'artifactr' in app_pages else PAGE_POLICY
        self.app_manager = app_build.AppManager(app_pages, app_policy, log=log)
        super().__init__(('127.0.0.1', port), Handler)

    def push_changed(self, count=None):
        """A change of the push subscriptions: the push watcher and the open queue follow it."""
        if phone_routes is not None:
            phone_routes.push_changed(self, count)

    def server_bind(self):
        # HTTPServer.server_bind names the server with socket.getfqdn, a reverse lookup that can wait on the network
        # (macOS) before the server listens. No answer uses the name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class UnixHandler(Handler):
    """A request of the Unix socket. Its peer has no address (client_address is ''), so the log names it `unix`."""
    # A Unix socket has no TCP options.
    disable_nagle_algorithm = False

    def address_string(self):
        return 'unix'


class UnixServer(QuietDrops, socketserver.ThreadingUnixStreamServer):
    """The listener of the serve host on a Unix stream socket. Each request goes to a UnixHandler whose `server` is the
    TCP server: the same state, port, cookie name, config reads and open sockets. `address` is the path of the socket
    or its name through a descriptor of its folder (serve_socket)."""
    daemon_threads = True
    # A connect of tailscaled to a full backlog fails at once (EAGAIN), and tailscaled then dials the path by name,
    # which a path over the limit cannot take; 5, the default, was full on the live host.
    request_queue_size = 128

    def __init__(self, address, main):
        self.main = main
        super().__init__(address, UnixHandler)

    def finish_request(self, request, client_address):
        UnixHandler(request, client_address, self.main)


def serve_socket(main, path):
    """The UnixServer at `path` with mode 0600, or None with one log line. A socket file that no server answers on is
    removed first; any other file at `path` stays and turns the Unix listener off (TCP keeps running). A path over the
    limit of a Unix socket address (store_lib.serve_socket_fit) gets one log line: on Linux the bind and the check of
    an old socket go through /proc/self/fd/<n> of the folder, which has no such limit; elsewhere no listener opens."""
    by_folder, warning = store_lib.serve_socket_fit(path)
    if warning and not by_folder:
        log(f'serve socket off: {path}: {warning}')
        return None
    if warning:
        log(f'serve socket {path}: {warning}')
    folder = None
    try:
        address = str(path)
        if by_folder:
            folder = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            address = f'/proc/self/fd/{folder}/{path.name}'
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not stat.S_ISSOCK(mode):
            log(f'serve socket off: {path} is not a socket; it stays')
            return None
        if mode is not None:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(1)
                try:
                    probe.connect(address)
                except ConnectionRefusedError:
                    os.unlink(path)
                else:
                    log(f'serve socket off: a server answers on {path}')
                    return None
        mask = os.umask(0o177)
        try:
            unix = UnixServer(address, main)
        finally:
            os.umask(mask)
        os.chmod(path, 0o600)
        unix.inode = os.lstat(path).st_ino
    except OSError as error:
        log(f'serve socket off: {error}')
        return None
    finally:
        if folder is not None:
            os.close(folder)
    log(f'tailnet serve socket {path}: the only listener of the serve host')
    return unix


def close_serve_socket(unix, path):
    """Stop the Unix listener and remove its socket file, only when it is still the file of this listener."""
    unix.shutdown()
    unix.server_close()
    try:
        info = os.lstat(path)
        if stat.S_ISSOCK(info.st_mode) and info.st_ino == unix.inode:
            os.unlink(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# The retention sweep
# ---------------------------------------------------------------------------
def sweep_once(store):
    """One sweep. The setting comes from the configuration file at each sweep, so a change needs no restart."""
    try:
        days = store_lib.retention_of(store_lib.load_config())
    except store_lib.ConfigError as error:
        log(f'sweep: skipped: {error}')
        return
    gone, left = store_lib.sweep(store, days, store_lib.now_utc())
    if gone:
        log(f'sweep: deleted {len(gone)} artifact' + ('' if len(gone) == 1 else 's') + f' older than {days} days')
    for path in left:
        log(f'sweep: cannot remove the scratch directory {path}; remove it by hand')


def sweeper(store, stop):
    while not stop.wait(SWEEP_SECONDS):
        try:
            sweep_once(store)
        except Exception as error:
            log(f'sweep: error: {type(error).__name__}: {error}')


def artifact_facts(store):
    """{slug: (version, title, archived)} of the store, for the event channel."""
    return {meta['slug']: (store_lib.version(meta), str(meta.get('title') or meta['slug']), store_lib.archived(meta))
            for meta in store_lib.artifacts(store)}


def module_states(memory):
    """{module name: True when it runs} for the event channel: this server, and Walkr, the memory viewer and the chat
    bridge when they are installed. The bridge is no server: it counts as running while it is installed."""
    states = {'artifactr': True, 'travelr': True}
    if walkr_front.installed():
        states['walkr'] = walkr_front.socket_state() == 'open'
    if memory_front.installed():
        states['memory'] = memory_running(memory)
    if phone_routes is not None:
        phone_routes.add_module_state(states)
    return states


def startup_config():
    """Read the configuration file once at startup. Returns `(data, error)`: either `(dict, None)` (with `{}` when
    absent) or `(None, ConfigError)`."""
    try:
        return store_lib.load_config(), None
    except store_lib.ConfigError as error:
        return None, error


def public_origin(data=None, error=None):
    """(origin, site) of the config key publicOrigin or the old key walkrPublicOrigin (store_lib.public_origin_of),
    derived from the startup config snapshot. A file or a value that is not valid logs one line and gives
    (None, False): the server then admits only local requests (fail closed)."""
    if data is None and error is None:
        data, error = startup_config()
    if error is not None:
        log(f'public origin off: {error}')
        return None, False
    try:
        origin, site = store_lib.public_origin_of(data)
    except store_lib.ConfigError as config_error:
        log(f'public origin off: {config_error}')
        return None, False
    if origin:
        log(f'public origin {origin} ({"the whole server" if site else "the Walkr page only: the old key"})')
    return origin, site


def tailnet_log(public, data=None, error=None):
    """One line in the log at the start when a tailnet key is set (configured, invalid or conflicting with
    publicOrigin or walkrPublicOrigin), or a `tailnet serve host off` line when the configuration file cannot be read
    or parsed. No line when the file is absent or both keys are absent or null. Returns the conflicting host, or None.
    Derived from the same startup config snapshot as public_origin; the server reads the keys again at each request."""
    if data is None and error is None:
        data, error = startup_config()
    if error is not None:
        log(f'tailnet serve host off: {error}')
        return public.removeprefix('https://') if public else None
    if store_lib.tailnet_conflict(data, public):
        log('tailnet serve host conflict: it is the host of the public origin; requests for that host are refused')
        return public.removeprefix('https://')
    try:
        tailnet = store_lib.tailnet_of(data)
    except store_lib.ConfigError as config_error:
        log(f'tailnet serve host off: {config_error}')
        return None
    if tailnet:
        if phone_routes is None:
            log(f'tailnet serve host {tailnet[0]} off: the phone parts are not in this edition')
        else:
            log(f'tailnet serve host {tailnet[0]}: the Chatr pages for the owner login of tailscale serve')
    return None


def authentik_log(public, site, data=None, error=None):
    """One log line at the start about the key publicAuthentikUsers when it is set; none when it is absent or null.
    proxy_login reads the key again at each request, so the line tells only the state of the start."""
    if error is not None or data is None:
        return
    try:
        users = store_lib.public_users_of(data)
    except store_lib.ConfigError as config_error:
        log(f'Authentik login off: {config_error}')
        return
    if users is None:
        return
    if not (public and site):
        log(f'Authentik login off: {store_lib.PUBLIC_USERS_KEY} needs the key {store_lib.PUBLIC_KEY}')
        return
    log(f'Authentik login: {len(users)} allowed user name' + ('' if len(users) == 1 else 's')
        + ' on the public origin, for a client socket of this user')


def owner_rail_upstream(data=None, error=None):
    """('127.0.0.1', port, '/a2ui') of the config key ownerRailUpstream (store_lib.owner_rail_upstream_of), derived
    from the startup config snapshot, or None when absent or invalid (fail closed)."""
    if data is None and error is None:
        data, error = startup_config()
    if error is not None:
        return None
    try:
        upstream = store_lib.owner_rail_upstream_of(data)
    except store_lib.ConfigError as config_error:
        log(f'owner rail upstream off: {config_error}')
        return None
    if upstream:
        host, port, path = upstream
        log(f'owner rail upstream ws://{host}:{port}{path}')
    return upstream


def owner_rail_host_name(data=None, error=None):
    """The label of the config key ownerRailHostName (store_lib.owner_rail_host_name_of), derived from the startup
    config snapshot, or None when absent or invalid (fail closed: no label)."""
    if data is None and error is None:
        data, error = startup_config()
    if error is not None:
        return None
    try:
        return store_lib.owner_rail_host_name_of(data)
    except store_lib.ConfigError as config_error:
        log(f'owner rail host label off: {config_error}')
        return None


def app_pages_setting(data=None, error=None):
    """The frozenset of the servr section names from config key `appPages`, derived from the startup config snapshot,
    or empty when absent or invalid (fail closed: serve classic pages). A name that another server reads (`walkr`)
    is valid in the key but is not a servr section."""
    if data is None and error is None:
        data, error = startup_config()
    if error is not None:
        return frozenset()
    try:
        return store_lib.app_pages_of(data) - store_lib.OTHER_SERVER_APP_PAGES
    except store_lib.ConfigError as config_error:
        log(f'app pages off: {config_error}')
        return frozenset()


def main(argv=None):
    parser = argparse.ArgumentParser(description='servr, the local tenant-servr server')
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args(argv)
    # SIGUSR1 writes the stack of each thread to the log: the CLI sends it when the server gives no /healthz answer.
    faulthandler.register(signal.SIGUSR1)
    store = store_lib.store_dir()
    store_lib.make_store(store)
    # A new token of the event channel for each run, in a file that only this user can read.
    # The memory viewer: a child process with the settings file of the user. It starts beside the first answers of
    # this server, and again at a request when it is gone.
    memory = memory_front.Child(store_lib.config_path().parent / memory_front.SETTINGS, walkr_front.child_env(), log)
    logins = login_lib.Logins(store_lib.config_path().parent / login_lib.VERIFIER,
                              sessions_path=store_lib.state_dir() / login_lib.SESSIONS_FILE, log=log)
    if logins.current() is None:
        log('login: no valid verifier file; each protected route is refused until servr login rotate')
    # The bind comes first: a server that cannot bind writes no token file, so the tokens of a running server stay.
    # Derive public admission, tailnet conflict seed and owner-rail upstream from one startup config read.
    config_data, config_error = startup_config()
    public, public_site = public_origin(config_data, config_error)
    conflict_host = tailnet_log(public, config_data, config_error)
    rail = phone_routes.make_rail(config_data, config_error) if phone_routes is not None else None
    rail_host = owner_rail_host_name(config_data, config_error) if phone_routes is not None else None
    server = Server(args.port, store, memory=memory, public=public, logins=logins, public_site=public_site,
                    tailnet_conflict=conflict_host, rail=rail, rail_host_name=rail_host,
                    app_pages=app_pages_setting(config_data, config_error))
    server.app_manager.current()
    if phone_routes is not None:
        phone_routes.startup_log(server)
    # The first start with the seen marks records the rollout time: each artifact of before counts as opened.
    try:
        server.seen.ensure()
    except OSError as error:
        log(f'band counts: seen marks not written: {type(error).__name__}')
    server.cli_token = events.write_token(store_lib.state_dir(), login_lib.CLI_TOKEN_FILE)
    hub = server.hub = events.Hub(events.write_token(store_lib.state_dir()), lambda: artifact_facts(str(store)),
                                  lambda: module_states(memory))
    # The serve host has its own listener only when the phone routes are present and the tailnet keys are valid at
    # the start (before other threads, because serve_socket sets the umask).
    socket_path = store_lib.serve_socket_path()
    unix = serve_socket(server, socket_path) if (phone_routes is not None and tailnet_config(server)) else None
    if unix is not None:
        threading.Thread(target=unix.serve_forever, daemon=True).start()
    authentik_log(public, public_site, config_data, config_error)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    # The first sweep runs before the first answer, so a /healthz answer means that it is done.
    sweep_once(str(store))
    stop = threading.Event()
    threading.Thread(target=sweeper, args=(str(store), stop), daemon=True).start()
    # The picture of a page is a screenshot of what its viewer shows.
    threading.Thread(target=store_lib.thumbnail_worker, daemon=True,
                     args=(store, stop, lambda meta, source: view_of(meta)[1](meta, source, None))).start()
    threading.Thread(target=events.watcher, args=(hub, stop), daemon=True).start()
    threading.Thread(target=memory.target, daemon=True).start()
    if phone_routes is not None:
        phone_routes.start_background(server)
    log(f'listening on 127.0.0.1:{args.port}, pid {os.getpid()}, store {store}')
    try:
        server.serve_forever()
    finally:
        stop.set()
        if phone_routes is not None:
            phone_routes.stop_before_hub(server)
        server.configuratr.stop()
        # Each client of the event channel gets the stop event; its thread has a moment to send it.
        watched = hub.watched()
        hub.close()
        if watched:
            time.sleep(0.3)
        if phone_routes is not None:
            phone_routes.stop_after_hub(server)
        memory.stop()
        if unix is not None:
            close_serve_socket(unix, socket_path)
        server.server_close()
        log('stopped')
    return 0


if __name__ == '__main__':
    sys.exit(main())

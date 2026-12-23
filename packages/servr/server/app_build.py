"""The SvelteKit app build reader and build runner for servr.

The build output lives outside the checkout under `~/.local/share/tenant-servr/app/` (`$XDG_DATA_HOME/tenant-servr/app/`):
each build writes a new folder `<source hash>/` (or `<source hash>-<nonce>/` on a rebuild of the same source),
validates it, switches `current` in one atomic rename, updates `previous` to the prior build, and prunes older build
folders and stale `.staging-*` folders while keeping `current` and `previous`.

The server reads one build as a single unit: `200.html` (plus its stored `.br` and `.gz` variants), the SHA-256 CSP
hashes of every inline `<script>` element of `200.html`, and the table of build files under `/_app/` (with their
smaller stored `.br` and `.gz` paths). When `current` is absent, unreadable, invalid, or does not match the current
source hash of `packages/servr/app/`, the server returns None and serves the classic server-rendered page. Content-
hashed `/_app/immutable/*` names may still be served from the previous kept build so open tabs can finish loading
lazy chunks across a rebuild.

Python 3 standard library only.
"""
import base64
import contextlib
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
from urllib.parse import quote, unquote

import artifactr_store as store_lib

APP_DIR = Path(__file__).resolve().parent.parent / 'app'
APP_FALLBACK = '200.html'
BUILD_META = 'build-meta.json'
ROUTE_PRELOADS = 'route-preloads.json'
ROUTE_PRELOADS_SCRIPT = 'scripts/write-route-preloads.mjs'
# Optional service worker of the build, when present at the top of the build folder. Only the worker route of
# its section serves it; `/_app/` never names it.
SERVICE_WORKER = '/service-worker.js'
# The build version on each app page and on each answer of a read below /api/v1/ while a build is active. A shell of
# another build reads no answer with it: it reloads (src/lib/client/http.ts).
VERSION_HEADER = 'X-Servr-App-Version'
# The parts of the head of 200.html that a section with its own head replaces.
HEAD_VIEWPORT = re.compile(r'<meta name="viewport"[^>]*>')
HEAD_TITLE = re.compile(r'<title>[^<]*</title>')
HEAD_THEME_SCRIPT = '<script src="/static/theme.js"></script>'
CURRENT_LINK = 'current'
PREVIOUS_LINK = 'previous'
BUILD_LOCK = '.build.lock'
DEPS_STAMP = 'node_modules/.servr-lock.sha256'
SOURCE_HASH_TTL = 2.0
BUILD_DIR_NAME = re.compile(r'^[0-9a-f]{16}(?:-[0-9a-f]{8})?$')
STAGING_DIR_NAME = re.compile(r'^\.staging-[0-9a-f]{16}-(?P<pid>[1-9][0-9]*)-[0-9a-f]{8}$')
SKIP_DIRS = frozenset(('node_modules', '.svelte-kit', 'build', '.vite', '__pycache__'))
APP_TYPES = {
    '.js': 'text/javascript; charset=utf-8',
    '.mjs': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.json': 'application/json',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.woff2': 'font/woff2',
    '.webmanifest': 'application/manifest+json',
}
# A <script> element of the fallback page: its attributes and its exact text. As in the HTML tokenizer, an end tag is
# </script and then ">", or a space, TAB, LF, FF, CR or "/" and any text up to ">".
SCRIPT_ELEMENT = re.compile(r'<script(?P<attrs>(?:\s[^>]*)?)>(?P<text>.*?)</script(?:[\t\n\f\r /][^>]*)?>', re.S | re.I)
# Any `/_app/...` asset reference inside `200.html` (link hrefs and boot dynamic imports, ignoring query/fragment).
APP_ASSET_REF = re.compile(r'''(?P<quote>["'])(?P<path>/_app/[^"'\s?#]+)(?:[?#][^"'\s]*)?(?P=quote)''')
# Safe RFC 8288 Link target path: origin-relative, no whitespace, angle brackets, delimiters, query, or fragment.
SAFE_LINK_TARGET = re.compile(r"^/[A-Za-z0-9._~!$&\x27()*+:@/%-]+$")
# The query of a first read (route-reads.json): plain `name=value` pairs joined by `&`, safe characters only.
SAFE_READ_QUERY = re.compile(r'^[A-Za-z0-9_-]+=[A-Za-z0-9._~-]*(?:&[A-Za-z0-9_-]+=[A-Za-z0-9._~-]*)*$')
ROUTE_PARAM_SEGMENT = re.compile(r'^\[(?P<rest>\.\.\.)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?:=[A-Za-z_][A-Za-z0-9_]*)?\]$')
READ_PARAM_REF = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)\}')
NODE_MAJOR = 24
NODE_VERSION = re.compile(r'^v(?P<major>[0-9]+)\.(?P<minor>[0-9]+)\.(?P<patch>[0-9]+)')
REQUIRED_MODULES = (
    'node_modules/@sveltejs/kit/svelte-kit.js',
    'node_modules/vite/bin/vite.js',
    'node_modules/@sveltejs/adapter-static/index.js',
)


class BuildError(Exception):
    """A failure of `servr build` with its CLI exit code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def source_hash(app_dir=APP_DIR):
    """Deterministic 16-hex SHA-256 over the source files of `app_dir`, skipping dependencies and caches."""
    root = Path(app_dir)
    if not root.is_dir():
        return None
    digest = hashlib.sha256()
    paths = []

    def on_error(err):
        raise err

    for current, dirs, files in os.walk(root, onerror=on_error):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        rel_dir = Path(current).relative_to(root)
        for name in sorted(files):
            if name.endswith('.tsbuildinfo'):
                continue
            full = Path(current) / name
            if full.is_file() and not full.is_symlink():
                paths.append(((rel_dir / name).as_posix(), full))
    if not paths:
        return None
    for rel_posix, full in sorted(paths):
        digest.update(rel_posix.encode('utf-8'))
        digest.update(b'\0')
        digest.update(full.read_bytes())
        digest.update(b'\0')
    return digest.hexdigest()[:16]


def inline_script_hashes(page_bytes):
    """The CSP source `'sha256-<base64>'` of each inline `<script>` element of `page_bytes` (no `src` attribute)."""
    hashes = []
    for element in SCRIPT_ELEMENT.finditer(page_bytes.decode('utf-8')):
        if re.search(r'\ssrc\s*=', element['attrs'], re.I):
            continue
        digest = base64.b64encode(hashlib.sha256(element['text'].encode('utf-8')).digest()).decode('ascii')
        hashes.append(f"'sha256-{digest}'")
    return hashes


def referenced_app_files(page_bytes):
    """Sorted unique `/_app/...` paths referenced by `200.html` (ignoring any query or fragment)."""
    return sorted({match.group('path') for match in APP_ASSET_REF.finditer(page_bytes.decode('utf-8'))})


def preferred_encoding(headers, available):
    """Choose the best precompressed encoding from `available` (subset of ('br', 'gzip')) for RFC 9110
    Accept-Encoding headers. Prefers 'br' over 'gzip' on equal q-value. Returns None when neither is accepted."""
    if not available or headers is None:
        return None
    scores = {}
    star_q = None
    fields = headers.get_all('Accept-Encoding') if hasattr(headers, 'get_all') else None
    if fields is None:
        single = headers.get('Accept-Encoding') if hasattr(headers, 'get') else None
        fields = [single] if single else []
    for field in fields:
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
            if coding == 'x-gzip':
                coding = 'gzip'
            if coding in ('br', 'gzip'):
                scores[coding] = q if coding not in scores else max(scores[coding], q)
            elif coding == '*':
                star_q = q if star_q is None else max(star_q, q)

    def q_of(name):
        if name in scores:
            return scores[name]
        return star_q if star_q is not None else 0.0

    candidates = [(q_of(name), 1 if name == 'br' else 0, name) for name in ('br', 'gzip') if name in available]
    candidates = [item for item in candidates if item[0] > 0.0]
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][2]


def _is_build_dir_name(name):
    """True when `name` has the build folder form: 16 lowercase hex chars, optionally `-` and 8 hex chars."""
    return bool(BUILD_DIR_NAME.fullmatch(name))


def _is_staging_dir_name(name):
    """True when `name` has the generated staging folder form: `.staging-<16 hex>-<pid>-<8 hex>`."""
    return bool(STAGING_DIR_NAME.fullmatch(name))


def _resolve_contained_dir(root, link):
    """Resolve `link` strictly and require a direct child build directory of `root`."""
    root_real = Path(root).resolve(strict=True)
    resolved = Path(link).resolve(strict=True)
    if resolved.parent != root_real or not resolved.is_dir() or not _is_build_dir_name(resolved.name):
        raise ValueError(f'{link} does not resolve to a direct build folder in {root_real}')
    return resolved


def _is_contained_regular_file(folder, path):
    """True when `path` is a regular file (not a symlink) whose resolved location stays inside `folder`."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        return path.resolve(strict=True).is_relative_to(folder)
    except (OSError, RuntimeError):
        return False


def _read_optional(folder, path):
    if not _is_contained_regular_file(folder, path):
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def _smaller_encoded_path(folder, path, raw_size):
    """Return `path` only when it is a contained regular file (not a symlink) smaller than `raw_size`."""
    if not _is_contained_regular_file(folder, path):
        return None
    try:
        return path if path.stat().st_size < raw_size else None
    except OSError:
        return None


def _compile_route_pattern(route_id):
    """Compile a SvelteKit route id (e.g. `/travelr/repos/[name]`) into `(regex, frozenset(param_names))`."""
    if not isinstance(route_id, str) or not route_id.startswith('/') or any(c in route_id for c in ' \t\r\n?#<>;,'):
        raise ValueError(f'invalid route id: {route_id!r}')
    parts = []
    param_names = set()
    for seg in route_id.split('/'):
        if not seg:
            continue
        if seg.startswith('(') and seg.endswith(')'):
            continue
        if '[' in seg or ']' in seg:
            match = ROUTE_PARAM_SEGMENT.fullmatch(seg)
            if match is None:
                raise ValueError(f'unsupported route segment {seg!r} in {route_id!r}')
            name = match.group('name')
            if name in param_names:
                raise ValueError(f'duplicate route param {name!r} in {route_id!r}')
            param_names.add(name)
            parts.append(f'(?P<{name}>.+)' if match.group('rest') else f'(?P<{name}>[^/]+)')
        else:
            parts.append(re.escape(seg))
    regex_text = '^/$' if not parts else '^/' + '/'.join(parts) + '/?$'
    return re.compile(regex_text), frozenset(param_names)


def _load_route_preloads(folder, files):
    """Load and validate optional `route-preloads.json` next to `200.html`."""
    preloads_path = folder / ROUTE_PRELOADS
    if not preloads_path.exists() and not preloads_path.is_symlink():
        return ()
    if not _is_contained_regular_file(folder, preloads_path):
        raise ValueError(f'{preloads_path} is not a regular file inside {folder}')
    raw = json.loads(preloads_path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict) or raw.get('version') != 1 or not isinstance(raw.get('routes'), list):
        raise ValueError(f'{preloads_path} has an invalid structure')
    compiled = []
    for entry in raw['routes']:
        if not isinstance(entry, dict):
            raise ValueError(f'{preloads_path} contains a non-object route entry')
        route_id = entry.get('id')
        pattern, param_names = _compile_route_pattern(route_id)
        modules = entry.get('modules', [])
        styles = entry.get('styles', [])
        reads = entry.get('reads', [])
        for field_name, items in (('modules', modules), ('styles', styles), ('reads', reads)):
            if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
                raise ValueError(f'{preloads_path} route {route_id!r} field {field_name} must be a string list')
        for mod in modules:
            if not mod.startswith('/_app/') or mod not in files or not SAFE_LINK_TARGET.fullmatch(mod):
                raise ValueError(f'{preloads_path} route {route_id!r} references invalid module {mod!r}')
        for css in styles:
            if not css.startswith('/_app/') or css not in files or not SAFE_LINK_TARGET.fullmatch(css):
                raise ValueError(f'{preloads_path} route {route_id!r} references invalid style {css!r}')
        for read in reads:
            if not read.startswith('/api/'):
                raise ValueError(f'{preloads_path} route {route_id!r} has non-API read {read!r}')
            for ref in READ_PARAM_REF.finditer(read):
                if ref.group(1) not in param_names:
                    raise ValueError(f'{preloads_path} route {route_id!r} read {read!r} uses unknown param')
            if READ_PARAM_REF.search(read.partition('?')[2]):
                raise ValueError(f'{preloads_path} route {route_id!r} read {read!r} has a param in its query')
            skeleton = READ_PARAM_REF.sub('param', read)
            if not _safe_read_target(skeleton):
                raise ValueError(f'{preloads_path} route {route_id!r} has unsafe read target {read!r}')
        compiled.append((route_id, pattern, tuple(modules), tuple(styles), tuple(reads)))
    return tuple(compiled)


def head_fits(page):
    """True when a section with its own head can use this 200.html: one head, viewport, title and theme.js script."""
    doc = page.decode('utf-8')
    return (doc.count('<head>') == 1 and doc.count('</head>') == 1 and len(HEAD_VIEWPORT.findall(doc)) == 1
            and len(HEAD_TITLE.findall(doc)) == 1 and doc.count(HEAD_THEME_SCRIPT) == 1)


def _safe_read_target(target):
    """True when a first read is a safe Link target: a SAFE_LINK_TARGET path and an optional SAFE_READ_QUERY query.
    The preload target must equal the URL of the client fetch, query string included."""
    path, mark, query = target.partition('?')
    return bool(SAFE_LINK_TARGET.fullmatch(path)) and (not mark or bool(SAFE_READ_QUERY.fullmatch(query)))


def _route_param(value):
    """The route parameter `value` for a read target: decoded (strict UTF-8) and encoded like encodeURIComponent.
    Raises ValueError for a dot segment (`.` or `..`, raw or percent-encoded): the browser would resolve it to
    another read."""
    decoded = unquote(value, encoding='utf-8', errors='strict')
    if decoded in ('.', '..'):
        raise ValueError('dot segment')
    return quote(decoded, safe="-_.!~*'()")


def _format_route_links(route, match):
    """Build the RFC 8288 `Link` header value for a matched route and regex match."""
    _route_id, _pattern, modules, styles, reads = route
    links = []
    for read in reads:
        try:
            expanded = READ_PARAM_REF.sub(lambda m: _route_param(match.group(m.group(1))), read)
        except ValueError:  # UnicodeDecodeError is a ValueError
            continue
        if expanded.startswith('/api/') and _safe_read_target(expanded):
            links.append(f'<{expanded}>; rel=preload; as=fetch; crossorigin=anonymous')
    for css in styles:
        links.append(f'<{css}>; rel=preload; as=style; crossorigin=anonymous')
    for mod in modules:
        links.append(f'<{mod}>; rel=modulepreload')
    return ', '.join(links) if links else None


class AppBuild:
    """One immutable snapshot of a built app folder: the fallback page, its CSP policy and its file map."""

    def __init__(self, folder, page_policy, expected_hash=None, data_root=None):
        self.folder = Path(folder).resolve(strict=True)
        if data_root is not None:
            root_real = Path(data_root).resolve(strict=True)
            if self.folder.parent != root_real or not _is_build_dir_name(self.folder.name):
                raise ValueError(f'{self.folder} is not a direct build folder in {root_real}')
        meta_path = self.folder / BUILD_META
        if not _is_contained_regular_file(self.folder, meta_path):
            raise ValueError(f'{meta_path} is missing or not a regular file')
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        if not isinstance(meta, dict) or not isinstance(meta.get('sourceHash'), str):
            raise ValueError(f'{meta_path} has no sourceHash')
        self.source_hash = meta['sourceHash']
        if expected_hash is not None and self.source_hash != expected_hash:
            raise ValueError(f'build sourceHash {self.source_hash} does not match source {expected_hash}')
        self.version = meta.get('version') if isinstance(meta.get('version'), str) else self.source_hash
        fallback_path = self.folder / APP_FALLBACK
        if not _is_contained_regular_file(self.folder, fallback_path):
            raise ValueError(f'{fallback_path} is missing or not a regular file')
        self.page = fallback_path.read_bytes()
        page_br = _read_optional(self.folder, self.folder / (APP_FALLBACK + '.br'))
        page_gz = _read_optional(self.folder, self.folder / (APP_FALLBACK + '.gz'))
        self.page_br = page_br if page_br is not None and len(page_br) < len(self.page) else None
        self.page_gz = page_gz if page_gz is not None and len(page_gz) < len(self.page) else None
        self.hashes = inline_script_hashes(self.page)
        self.policy = (
            page_policy.replace("script-src 'self'", "script-src 'self' " + ' '.join(self.hashes))
            if self.hashes else page_policy
        )
        self.files = {}
        for current_dir, dirs, files in os.walk(self.folder, followlinks=False):
            dirs[:] = sorted(name for name in dirs if not (Path(current_dir) / name).is_symlink())
            for name in sorted(files):
                path = Path(current_dir) / name
                if not _is_contained_regular_file(self.folder, path):
                    continue
                rel = path.relative_to(self.folder).as_posix()
                if rel in (APP_FALLBACK, BUILD_META, ROUTE_PRELOADS) or rel.endswith(('.br', '.gz')):
                    continue
                content_type = APP_TYPES.get(path.suffix)
                if content_type is None:
                    continue
                raw_size = path.stat().st_size
                br_path = _smaller_encoded_path(self.folder, Path(str(path) + '.br'), raw_size)
                gz_path = _smaller_encoded_path(self.folder, Path(str(path) + '.gz'), raw_size)
                self.files['/' + rel] = (path, content_type, br_path, gz_path)
        if not self.files:
            raise ValueError(f'{self.folder} has no app assets')
        refs = referenced_app_files(self.page)
        if not refs:
            raise ValueError(f'{fallback_path} references no /_app/ files')
        missing = [ref for ref in refs if ref not in self.files]
        if missing:
            raise ValueError(f'{fallback_path} references missing file(s): {", ".join(missing)}')
        self.route_preloads = _load_route_preloads(self.folder, self.files)

    def route_link_header(self, path):
        """RFC 8288 Link header value for `path`'s matched app route, or None when no route matches."""
        if not path or not self.route_preloads:
            return None
        clean_path = path.split('?', 1)[0].split('#', 1)[0]
        for route in self.route_preloads:
            match = route[1].fullmatch(clean_path)
            if match is not None:
                return _format_route_links(route, match)
        return None

    def policy_for(self, base_policy):
        """`base_policy` with the SHA-256 hash of each inline script of this build added to `script-src 'self'`."""
        if not self.hashes:
            return base_policy
        return base_policy.replace("script-src 'self'", "script-src 'self' " + ' '.join(self.hashes))

    def page_response(self, request_headers, path=None, policy=None, head_transform=None):
        """(body, headers) for the fallback page: precompressed .br or .gz when accepted, CSP with hashes, no-cache,
        and the build version (VERSION_HEADER). `policy`: the policy of the section instead of the page policy of the
        manager (the hashes join it). `head_transform`: a function of the page bytes that gives the page of the
        section (the head of each host); the answer is then the raw page, and the server compresses it."""
        headers = {'Content-Security-Policy': self.policy if policy is None else self.policy_for(policy),
                   'Cache-Control': 'no-cache', VERSION_HEADER: self.version}
        link = self.route_link_header(path)
        if link:
            headers['Link'] = link
        if head_transform is not None:
            return head_transform(self.page), headers
        available = tuple(name for name, data in (('br', self.page_br), ('gzip', self.page_gz)) if data is not None)
        if available:
            headers['Vary'] = 'Accept-Encoding'
        chosen = preferred_encoding(request_headers, available)
        if chosen == 'br':
            headers['Content-Encoding'] = 'br'
            return self.page_br, headers
        if chosen == 'gzip':
            headers['Content-Encoding'] = 'gzip'
            return self.page_gz, headers
        return self.page, headers

    def file_response(self, name, request_headers):
        """(body, content_type, headers) for `/_app/...` file `name`, or None if absent or unreadable."""
        entry = self.files.get(name)
        if entry is None:
            return None
        cache = 'public, max-age=31536000, immutable' if name.startswith('/_app/immutable/') else 'no-cache'
        return self._stored_answer(entry, request_headers, {'Cache-Control': cache})

    def service_worker_response(self, request_headers, scope):
        """(body, content_type, headers) of the service worker of this build (SERVICE_WORKER at the top of the build
        folder, with its .br and .gz), for the path of the worker of the section `scope`, or None when the build has
        none. No-cache, `Service-Worker-Allowed: <scope>` and the build version."""
        entry = self.files.get(SERVICE_WORKER)
        if entry is None:
            return None
        return self._stored_answer(entry, request_headers, {
            'Cache-Control': 'no-cache', 'Service-Worker-Allowed': scope, VERSION_HEADER: self.version})

    @staticmethod
    def _stored_answer(entry, request_headers, headers):
        """(body, content_type, headers) of one stored file: its .br or .gz form when the request accepts it."""
        path, content_type, br_path, gz_path = entry
        available = tuple(enc for enc, p in (('br', br_path), ('gzip', gz_path)) if p is not None)
        if available:
            headers['Vary'] = 'Accept-Encoding'
        chosen = preferred_encoding(request_headers, available)
        target = path
        if chosen == 'br' and br_path is not None:
            headers['Content-Encoding'] = 'br'
            target = br_path
        elif chosen == 'gzip' and gz_path is not None:
            headers['Content-Encoding'] = 'gzip'
            target = gz_path
        try:
            return target.read_bytes(), content_type, headers
        except OSError:
            return None


class AppManager:
    """Keeps the active AppBuild in sync with `current` under `app_data_dir()` and the current app source hash.

    Reads the build as one unit and reloads atomically when `servr build` switches `current`, keeping the previous
    build so open tabs can still load old content-hashed `/_app/immutable/*` chunks. Falls back to None (classic
    pages) on any source read, symlink, containment, or build validation error.
    """

    def __init__(self, pages, page_policy, app_dir=APP_DIR, data_dir=None, log=None, source_ttl=SOURCE_HASH_TTL):
        self.pages = frozenset(pages)
        self.page_policy = page_policy
        self.app_dir = Path(app_dir)
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self._log = log or (lambda _msg: None)
        self._source_ttl = float(source_ttl)
        self._lock = threading.Lock()
        self._key = None
        self._link_key = None
        self._build = None
        self._previous_key = None
        self._previous = None
        self._disk_current_key = None
        self._disk_current = None
        self._disk_current_failed_at = None
        self._source_seq = 0
        self._source_cache_seq = 0
        self._source_hash = None
        self._source_checked_at = None
        self._last_note = None

    def _root(self):
        return self.data_dir if self.data_dir is not None else store_lib.app_data_dir()

    def _note(self, message):
        if message != self._last_note:
            self._last_note = message
            self._log(message)

    def _expected_source_hash(self, force=False):
        """Cached content hash with a short TTL; always hashes on expiry or `force=True`, outside `self._lock`."""
        with self._lock:
            now = time.monotonic()
            if (
                not force
                and self._source_checked_at is not None
                and self._source_hash is not None
                and (now - self._source_checked_at) < self._source_ttl
            ):
                return self._source_hash
            self._source_seq += 1
            my_seq = self._source_seq
            started_at = now
        try:
            digest = source_hash(self.app_dir)
        except Exception:
            with self._lock:
                if my_seq > self._source_cache_seq:
                    self._source_cache_seq = my_seq
                    self._source_hash = None
                    self._source_checked_at = None
            raise
        with self._lock:
            if my_seq > self._source_cache_seq:
                self._source_cache_seq = my_seq
                self._source_hash = digest
                self._source_checked_at = started_at
                return digest
            return self._source_hash

    def _sync_disk_current(self, root):
        """Return the validated disk `current` build (ignoring sourceHash), cached by its link key."""
        try:
            resolved = _resolve_contained_dir(root, root / CURRENT_LINK)
            meta_stat = (resolved / BUILD_META).stat()
            link_key = (str(resolved), meta_stat.st_mtime_ns)
        except Exception:
            with self._lock:
                self._disk_current_key = None
                self._disk_current = None
                self._disk_current_failed_at = None
            return None
        with self._lock:
            if link_key == self._disk_current_key:
                if self._disk_current is not None:
                    return self._disk_current
                if (
                    self._disk_current_failed_at is not None
                    and (time.monotonic() - self._disk_current_failed_at) < self._source_ttl
                ):
                    return None
        try:
            loaded = AppBuild(resolved, self.page_policy, expected_hash=None, data_root=root)
        except Exception:
            failed_at = time.monotonic()
            with self._lock:
                if self._disk_current_key != link_key or self._disk_current is None:
                    self._disk_current_key = link_key
                    self._disk_current = None
                    self._disk_current_failed_at = failed_at
            return None
        with self._lock:
            self._disk_current_key = link_key
            self._disk_current = loaded
            self._disk_current_failed_at = None
        return loaded

    def _sync_previous(self, root, current_folder):
        """Load the `previous` kept build from disk when its link changed, outside `self._lock`."""
        try:
            resolved = _resolve_contained_dir(root, root / PREVIOUS_LINK)
            if current_folder is not None and resolved == current_folder:
                return
            meta_stat = (resolved / BUILD_META).stat()
            prev_key = (str(resolved), meta_stat.st_mtime_ns)
        except Exception:
            return
        with self._lock:
            if prev_key == self._previous_key and self._previous is not None:
                return
        try:
            prev_build = AppBuild(resolved, self.page_policy, expected_hash=None, data_root=root)
        except Exception:
            return
        with self._lock:
            self._previous_key = prev_key
            self._previous = prev_build

    def current(self):
        """The active AppBuild matching the source, or None. Never raises."""
        if not self.pages:
            return None
        try:
            root = self._root()
            link = root / CURRENT_LINK
            try:
                resolved = _resolve_contained_dir(root, link)
                meta_stat = (resolved / BUILD_META).stat()
            except Exception as error:
                with self._lock:
                    self._key = None
                    self._link_key = None
                    self._build = None
                    self._note(f'app pages off: no valid build at {link} ({error}); '
                               'run servr build (classic pages stay active)')
                return None

            link_key = (str(resolved), meta_stat.st_mtime_ns)
            with self._lock:
                link_changed = link_key != self._link_key

            try:
                expected = self._expected_source_hash(force=link_changed)
            except Exception as error:
                with self._lock:
                    self._key = None
                    self._build = None
                    self._note(f'app pages off: cannot read app source {self.app_dir}: {error} '
                               '(classic pages stay active)')
                return None

            if expected is None:
                with self._lock:
                    self._key = None
                    self._build = None
                    self._note(f'app pages off: app source directory {self.app_dir} is absent')
                return None

            key = (link_key, expected)
            with self._lock:
                if key == self._key:
                    return self._build

            try:
                build = AppBuild(resolved, self.page_policy, expected_hash=expected, data_root=root)
            except Exception as error:
                with self._lock:
                    self._key = key
                    self._link_key = link_key
                    self._build = None
                    self._note(f'app pages off: {error}; run servr build (classic pages stay active)')
                return None

            with self._lock:
                old_build = self._build
                if old_build is not None and old_build.folder != build.folder:
                    self._previous = old_build
                    self._previous_key = self._link_key
                self._key = key
                self._link_key = link_key
                self._build = build
                self._disk_current_key = link_key
                self._disk_current = build
                self._disk_current_failed_at = None
                self._note(
                    f'app pages {sorted(self.pages)}: build {build.folder}, {len(build.files)} files, '
                    f'source {build.source_hash}, {len(build.hashes)} inline script(s): '
                    f'{" ".join(build.hashes) or "none"}'
                )
            self._sync_previous(root, build.folder)
            return build
        except Exception as error:
            with self._lock:
                self._key = None
                self._build = None
                self._note(f'app pages off: unexpected build check failure: {error} (classic pages stay active)')
            return None

    def file_response(self, name, request_headers):
        """Serve `/_app/...` from the current build, or `/_app/immutable/*` from the previous kept build."""
        if not self.pages:
            return None
        try:
            build = self.current()
            if build is not None:
                found = build.file_response(name, request_headers)
                if found is not None:
                    return found
            if not name.startswith('/_app/immutable/'):
                return None
            root = self._root()
            self._sync_previous(root, build.folder if build is not None else None)
            with self._lock:
                previous = self._previous
            if previous is not None:
                found = previous.file_response(name, request_headers)
                if found is not None:
                    return found
            # During a source change before rebuild, `current` may still hold valid content-hashed chunks for open tabs.
            if build is None:
                disk_current = self._sync_disk_current(root)
                if disk_current is not None:
                    return disk_current.file_response(name, request_headers)
            return None
        except Exception as error:
            with self._lock:
                self._note(f'app asset lookup failed: {error}')
            return None

    def state(self):
        """Why current() gives a build or none: `ok`, `build_mismatch` (a valid build of another app source) or
        `no_build` (no build, or one that is not valid)."""
        if self.current() is not None:
            return 'ok'
        return 'no_build' if self._sync_disk_current(self._root()) is None else 'build_mismatch'


# ---------------------------------------------------------------------------
# Node 24 discovery and `servr build`
# ---------------------------------------------------------------------------
def _node_version(executable):
    try:
        done = subprocess.run([str(executable), '--version'], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    match = NODE_VERSION.match(done.stdout.strip())
    if not match:
        return None
    return int(match.group('major')), int(match.group('minor')), int(match.group('patch'))


def _candidate_nodes():
    seen = set()

    def add(path):
        if not path:
            return None
        p = Path(path)
        key = str(p)
        if key in seen or not p.is_file() or not os.access(p, os.X_OK):
            return None
        seen.add(key)
        return p

    # 1. Explicit override, if set.
    override = os.environ.get('SERVR_NODE')
    if override:
        p = add(override)
        if p is not None:
            yield p
        return

    # 2. node on current PATH.
    on_path = shutil.which('node')
    if on_path:
        p = add(on_path)
        if p is not None:
            yield p

    # 3. Standard Node 24 managers and Homebrew paths (sorted newest first per manager).
    home = Path.home()
    roots = []
    nvm_dir = os.environ.get('NVM_DIR')
    if nvm_dir:
        roots.append(Path(nvm_dir) / 'versions/node')
    roots.append(home / '.nvm/versions/node')
    roots.append(home / '.local/share/fnm/node-versions')
    roots.append(home / '.volta/tools/image/node')
    roots.append(home / '.asdf/installs/nodejs')
    globs = (
        ('v24.*', 'bin/node'),
        ('v24.*', 'installation/bin/node'),
        ('24.*', 'bin/node'),
    )
    discovered = []
    for base in roots:
        if not base.is_dir():
            continue
        for pattern, tail in globs:
            for entry in base.glob(pattern):
                candidate = add(entry / tail)
                if candidate is not None:
                    discovered.append(candidate)
    for fixed in (Path('/opt/homebrew/opt/node@24/bin/node'), Path('/usr/local/opt/node@24/bin/node')):
        candidate = add(fixed)
        if candidate is not None:
            discovered.append(candidate)

    # Sort discovered candidates by semver descending.
    scored = []
    for candidate in discovered:
        ver = _node_version(candidate)
        if ver is not None and ver[0] == NODE_MAJOR:
            scored.append((ver, candidate))
    scored.sort(key=lambda item: item[0], reverse=True)
    for _, candidate in scored:
        yield candidate


def find_node24():
    """Return `(node_path, npm_path_or_None)` for a Node 24 executable (`>=24 <25`), or raise BuildError(4, ...)."""
    for candidate in _candidate_nodes():
        ver = _node_version(candidate)
        if ver is not None and ver[0] == NODE_MAJOR:
            sibling_npm = candidate.parent / 'npm'
            npm = sibling_npm if sibling_npm.is_file() and os.access(sibling_npm, os.X_OK) else None
            if npm is None:
                found_npm = shutil.which('npm')
                npm = Path(found_npm) if found_npm else None
            return candidate, npm
    raise BuildError(4, f'Node {NODE_MAJOR} (>={NODE_MAJOR} <{NODE_MAJOR + 1}) is required to build the servr app; '
                        'install Node 24 or set SERVR_NODE to a Node 24 executable')


def _lock_sha256(app_dir):
    return hashlib.sha256((Path(app_dir) / 'package-lock.json').read_bytes()).hexdigest()


def _write_deps_stamp(app_dir, lock_digest=None):
    root = Path(app_dir)
    digest = lock_digest if lock_digest is not None else _lock_sha256(root)
    stamp_path = root / DEPS_STAMP
    stamp_path.write_text(digest + '\n', encoding='utf-8')


def deps_ready(app_dir=APP_DIR):
    """True when `node_modules` holds the required build tools and matches `package.json` and `package-lock.json`."""
    root = Path(app_dir)
    if not all((root / rel).is_file() for rel in REQUIRED_MODULES):
        return False
    try:
        pkg = json.loads((root / 'package.json').read_text(encoding='utf-8'))
        lock_bytes = (root / 'package-lock.json').read_bytes()
        lock = json.loads(lock_bytes.decode('utf-8'))
        installed = json.loads((root / 'node_modules/.package-lock.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    packages = installed.get('packages') if isinstance(installed, dict) else None
    lock_packages = lock.get('packages') if isinstance(lock, dict) else None
    if not isinstance(packages, dict) or not isinstance(lock_packages, dict):
        return False
    wanted = {**(pkg.get('dependencies') or {}), **(pkg.get('devDependencies') or {})}
    for name, version in wanted.items():
        entry = packages.get('node_modules/' + name)
        if not isinstance(entry, dict) or entry.get('version') != version:
            return False
    stamp_path = root / DEPS_STAMP
    if stamp_path.is_symlink():
        return False
    if stamp_path.exists():
        if not stamp_path.is_file():
            return False
        try:
            recorded = stamp_path.read_text(encoding='utf-8').strip()
        except OSError:
            return False
        if recorded != hashlib.sha256(lock_bytes).hexdigest():
            return False
    # Always compare the installed tree against `package-lock.json` (version, integrity, and resolved when present).
    lock_mods = {k: v for k, v in lock_packages.items() if k.startswith('node_modules/') and isinstance(v, dict)}
    inst_mods = {k: v for k, v in packages.items() if k.startswith('node_modules/') and isinstance(v, dict)}
    if set(inst_mods) - set(lock_mods):
        return False
    for key, lock_entry in lock_mods.items():
        inst_entry = inst_mods.get(key)
        if inst_entry is None:
            if not lock_entry.get('optional'):
                return False
            continue
        if inst_entry.get('version') != lock_entry.get('version'):
            return False
        if lock_entry.get('integrity') is not None and inst_entry.get('integrity') != lock_entry.get('integrity'):
            return False
        if lock_entry.get('resolved') is not None and inst_entry.get('resolved') != lock_entry.get('resolved'):
            return False
    return True


def _run_step(cmd, cwd, env, label):
    try:
        done = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=600)
    except OSError as error:
        raise BuildError(3, f'{label} could not start: {error}') from None
    except subprocess.TimeoutExpired:
        raise BuildError(3, f'{label} timed out') from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or '').strip().splitlines()[-12:]
        suffix = ('\n' + '\n'.join(detail)) if detail else ''
        raise BuildError(3, f'{label} failed (exit {done.returncode}){suffix}')


def _atomic_symlink(target_root, link_name, target_name):
    tmp_link = target_root / f'.{link_name}-{os.getpid()}-{secrets.token_hex(4)}'
    os.symlink(target_name, tmp_link)
    try:
        os.replace(tmp_link, target_root / link_name)
    except OSError:
        tmp_link.unlink(missing_ok=True)
        raise


def _staging_is_active(name):
    """True when `.staging-<16 hex>-<pid>-<8 hex>` belongs to a running process."""
    match = STAGING_DIR_NAME.fullmatch(name)
    if not match:
        return False
    pid = int(match.group('pid'))
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


@contextlib.contextmanager
def _build_lock(target_root):
    """Take an exclusive, non-blocking flock on `<target_root>/.build.lock`."""
    target_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = target_root / BUILD_LOCK
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(str(lock_path), flags, 0o600)
    except OSError as error:
        raise BuildError(3, f'could not open build lock {lock_path}: {error}') from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BuildError(3, f'another servr build is already running ({lock_path})') from None
        except OSError as error:
            if error.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise BuildError(3, f'another servr build is already running ({lock_path})') from None
            raise BuildError(3, f'could not lock {lock_path}: {error}') from None
        yield lock_path
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def _linked_build_names(target_root):
    """Names of direct-child folders referenced by `current` or `previous` under `target_root`."""
    keep = set()
    for link_name in (CURRENT_LINK, PREVIOUS_LINK):
        link = target_root / link_name
        try:
            resolved = _resolve_contained_dir(target_root, link)
            keep.add(resolved.name)
        except (OSError, ValueError, RuntimeError):
            pass
        if link.is_symlink():
            try:
                raw = os.readlink(link)
                if '/' not in raw and raw not in ('', '.', '..'):
                    keep.add(raw)
            except OSError:
                pass
    return keep


def _is_referenced_build(target_root, folder):
    """True when either `current` or `previous` names `folder`."""
    return folder.name in _linked_build_names(target_root)


def _prune_old_builds(target_root):
    """Remove unreferenced build folders and stale generated `.staging-*` directories; leave all other entries."""
    keep = _linked_build_names(target_root) | {CURRENT_LINK, PREVIOUS_LINK, BUILD_LOCK}
    for entry in list(target_root.iterdir()):
        if entry.name in keep:
            continue
        if entry.is_symlink() or not entry.is_dir():
            continue
        if _is_staging_dir_name(entry.name):
            if not _staging_is_active(entry.name):
                shutil.rmtree(entry, ignore_errors=True)
        elif _is_build_dir_name(entry.name):
            shutil.rmtree(entry, ignore_errors=True)


def build_app(app_dir=APP_DIR, data_dir=None, install='auto', page_policy=None, if_needed=False):
    """Build `packages/servr/app/` into `<data_dir>/<source hash>/`, validate it, and atomically switch `current`.

    `install`: 'auto' (run `npm ci --ignore-scripts --include=dev` only when dependencies are missing or out of date),
    'always' (always run `npm ci --ignore-scripts --include=dev`), or 'never' (require dependencies to exist).
    When `if_needed` is True and `current` already holds a valid build matching the source hash, return it without
    rebuilding.
    Returns a summary dict with `sourceHash`, `version`, `dir`, `current`, `files`, `hashes` (and `reused`).
    """
    app_dir = Path(app_dir).resolve()
    if not (app_dir / 'package.json').is_file():
        raise BuildError(2, f'no app package.json in {app_dir}')

    src_hash = source_hash(app_dir)
    if not src_hash:
        raise BuildError(2, f'no source files found in {app_dir}')

    target_root = Path(data_dir).resolve() if data_dir is not None else store_lib.app_data_dir()
    policy = page_policy or "default-src 'none'; script-src 'self'"
    if if_needed:
        link = target_root / CURRENT_LINK
        try:
            resolved = _resolve_contained_dir(target_root, link)
            existing = AppBuild(resolved, policy, expected_hash=src_hash, data_root=target_root)
            return {
                'sourceHash': src_hash,
                'version': existing.version,
                'dir': str(existing.folder),
                'current': str(link),
                'files': len(existing.files),
                'hashes': existing.hashes,
                'reused': True,
            }
        except (OSError, ValueError, UnicodeDecodeError, RuntimeError):
            pass

    node_bin, npm_bin = find_node24()
    env = dict(os.environ)
    env['PATH'] = f'{node_bin.parent}:{env.get("PATH", "")}'

    with _build_lock(target_root):
        need_install = install == 'always' or (install == 'auto' and not deps_ready(app_dir))
        if need_install:
            if npm_bin is None:
                raise BuildError(4, 'npm is not found beside Node 24; cannot install app dependencies')
            try:
                lock_digest = _lock_sha256(app_dir)
            except OSError as error:
                raise BuildError(3, f'cannot read {app_dir}/package-lock.json: {error}') from None
            _run_step([str(npm_bin), 'ci', '--ignore-scripts', '--include=dev'],
                      app_dir, env, 'npm ci --ignore-scripts --include=dev')
            _write_deps_stamp(app_dir, lock_digest)
        elif not deps_ready(app_dir):
            raise BuildError(3, f'app dependencies in {app_dir}/node_modules are missing or do not match package-lock.json')

        staging = target_root / f'.staging-{src_hash}-{os.getpid()}-{secrets.token_hex(4)}'
        staging.mkdir(mode=0o700)

        build_env = {**env, 'SERVR_APP_VERSION': src_hash, 'SERVR_APP_OUT_DIR': str(staging)}
        final_dir = None
        placed = False
        try:
            _run_step([str(node_bin), 'node_modules/@sveltejs/kit/svelte-kit.js', 'sync'], app_dir, build_env,
                      'svelte-kit sync')
            _run_step([str(node_bin), 'node_modules/vite/bin/vite.js', 'build'], app_dir, build_env, 'vite build')
            if not (staging / APP_FALLBACK).is_file():
                raise BuildError(3, f'build produced no {APP_FALLBACK} in {staging}')
            if (app_dir / ROUTE_PRELOADS_SCRIPT).is_file():
                _run_step([str(node_bin), ROUTE_PRELOADS_SCRIPT], app_dir, build_env, 'route preloads')
                if not (staging / ROUTE_PRELOADS).is_file():
                    raise BuildError(3, f'build produced no {ROUTE_PRELOADS} in {staging}')
            meta = {'sourceHash': src_hash, 'version': src_hash}
            (staging / BUILD_META).write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
            # Place the finished build into its final directory, never mutating an active directory in place.
            candidate_dir = target_root / src_hash
            if candidate_dir.exists() or candidate_dir.is_symlink():
                candidate_dir = target_root / f'{src_hash}-{secrets.token_hex(4)}'
            os.replace(staging, candidate_dir)
            final_dir = candidate_dir
            placed = True
            # Validate the finished build from its final folder before touching `current` or `previous`.
            try:
                loaded = AppBuild(final_dir, policy, expected_hash=src_hash, data_root=target_root)
            except (OSError, ValueError, UnicodeDecodeError, RuntimeError) as error:
                raise BuildError(3, f'built app failed validation: {error}') from None
            # Rotate outgoing `current` into `previous` only when it is valid; switch `current` first.
            prior = None
            try:
                candidate_prior = _resolve_contained_dir(target_root, target_root / CURRENT_LINK)
                if candidate_prior != final_dir:
                    AppBuild(candidate_prior, policy, expected_hash=None, data_root=target_root)
                    prior = candidate_prior
            except (OSError, ValueError, UnicodeDecodeError, RuntimeError):
                prior = None
            _atomic_symlink(target_root, CURRENT_LINK, final_dir.name)
            if prior is not None:
                _atomic_symlink(target_root, PREVIOUS_LINK, prior.name)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            if placed and final_dir is not None and not _is_referenced_build(target_root, final_dir):
                shutil.rmtree(final_dir, ignore_errors=True)
            raise

        _prune_old_builds(target_root)
    return {
        'sourceHash': src_hash,
        'version': loaded.version,
        'dir': str(final_dir),
        'current': str(target_root / CURRENT_LINK),
        'files': len(loaded.files),
        'hashes': loaded.hashes,
        'reused': False,
    }

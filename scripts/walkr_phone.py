#!/usr/bin/env python3
"""Measure the Walkr Compare page in a browser: the classic page, the app page (walkr build) and the same page built
with no framework, on scratch Walkr servers, directly on their own ports and through scratch servr passes.

Usage: walkr_phone.py --cdp <host:port> --scratch <dir> [--runs 5] [--window 3] [--profiles phone,desktop]
                      [--paths direct,servr] [--json <file>] [--waterfall <file>]

`--cdp` is the DevTools address of a browser that the run may drive: a separate browser with its own profile on a
loopback address, never the browser of a person. `--scratch` is a new or empty folder (the script marks it), or a
folder that an earlier run marked. Everything that the run writes goes below it.

The run, in this order:
1. Three forms, each with its own scratch home and ports: `classic` (HUMAN_REVIEW_APP=0) and `app`
   (HUMAN_REVIEW_APP=1) run the Walkr package of this checkout; `nofw` runs a copy of it whose build folder holds the
   page bundled by Rolldown with no framework (minified, hashed names, stored .br and .gz files). All three share one
   scratch Compare root and one scratch Feedback root.
2. Made-up sessions with `walkr-compare --here create` and `walkr-feedback --here create`: one Feedback session of
   6 items, then one Compare session of 3 HTML options (the newest, so the page opens it). No private text.
3. `walkr-compare --here open` of each form starts its Walkr server and prints the page address. With the path
   `servr`, a scratch servr of each form (`servr setup --key-store file`, `servr start`) passes the page.
4. For each run, profile and path, each form in a turn that rotates: a new browser context, the first view and the
   repeat view in the same tab (scripts/servr_phone.py view()). The direct path sends `Accept-Encoding: br, gzip`.
5. The scratch servers stop (`servr off --keep-walkr`, then Walkr). On macOS, Walkr exits after its state folder
   gets a new name. On Linux, the script sends SIGTERM to each scratch Walkr server. The scratch folder stays.

Safety: each child process gets an environment that this script builds (HOME, XDG_CONFIG_HOME, XDG_STATE_HOME,
XDG_DATA_HOME, HUMAN_REVIEW_STATE_DIR, HUMAN_REVIEW_COMPARE_ROOT, HUMAN_REVIEW_FEEDBACK_ROOT and HUMAN_REVIEW_PORT
below the scratch folder, HUMAN_REVIEW_BIND=127.0.0.1); the run refuses to start a command when one of them is
missing or outside the folder. Each Walkr command gets `--here`, so the key `remote` of a servr config is never read.
One DevTools Fetch block of the whole browser fails each request that does not go to a scratch server, and each
request of servr_measure.STATE_PATHS outside /_walkr/ to a scratch servr; a script in each frame and worker refuses
a WebSocket to another address. The run stops when the block cannot be set, and when a view reached such a request.

`--waterfall <file>` writes the request waterfall of the first view of each form, profile and path: the run with the
median LCP, each request with its start, the end of its answer headers and of its body (ms from the page request),
its bytes on the wire, its type and the file or script that started it (DevTools `initiator`).

Exit 2 is a refusal of the arguments or of the scratch folder; exit 3 is a server, a browser or a page that does not
answer as expected.
"""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import servr_measure as measure  # noqa: E402
import servr_phone as phone  # noqa: E402

KIT = HERE.parent
WALKR = KIT / 'packages' / 'walkr'
SERVR = KIT / 'packages' / 'servr' / 'skills' / 'servr' / 'scripts' / 'servr'
MARKER = '.walkr-phone-scratch'
FORMS = ('classic', 'app', 'nofw')
LIVE_PORTS = (6790,)
# The variables that put each state of a child process below the scratch folder; the run refuses without each one.
SCRATCH_NAMES = ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'HUMAN_REVIEW_STATE_DIR',
                 'HUMAN_REVIEW_COMPARE_ROOT', 'HUMAN_REVIEW_FEEDBACK_ROOT')
DESKTOP = {'width': 1280, 'height': 800, 'deviceScaleFactor': 1, 'mobile': False}
APP_PATH = '/_walkr/compare/_app/'
PAGE = re.compile(r'http://127\.0\.0\.1:([0-9]+)(/_walkr/compare/g/[0-9a-f]{64})(?:#.*)?')
SOCKET_GUARD = """(() => {
  'use strict';
  const allowed = %s;
  if (!globalThis.WebSocket) return;
  globalThis.WebSocket = new Proxy(globalThis.WebSocket, {construct(target, args) {
    const url = new URL(String(args[0]), location.href);
    if (!allowed.includes(url.host)) throw new DOMException('blocked: ' + url.host, 'SecurityError');
    return Reflect.construct(target, args);
  }});
})();
"""
# Each LCP entry of the view: its time, its size and its element (tag, id and classes, and the nearest id above it),
# so the waterfall names the element of the LCP and shows a later, larger paint.
LCP_ELEMENTS = """(() => {
  window.__lcpEls = [];
  const name = (el) => el ? el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
    [...el.classList].map((c) => '.' + c).join('') + (!el.id && el.parentElement?.closest('[id]') ?
    ' in #' + el.parentElement.closest('[id]').id : '') : '(removed)';
  new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__lcpEls.push(
    [Math.round(e.renderTime || e.startTime), Math.round(e.size), name(e.element)]); })
    .observe({type: 'largest-contentful-paint', buffered: true});
})();
"""
# The page built with no framework: Rolldown of the page code of src/ (minified, hashed names), one minified CSS file
# by Lightning CSS, compare.html as the fallback page, stored .br and .gz copies, and build-meta.json with the source
# hash of the copy, so the reader of the Walkr server loads it as a build. Runs with the Node of the app tools.
NOFW_BUILD = r"""
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { createHash } from "node:crypto";
import { pathToFileURL } from "node:url";
const [pkg, tools] = process.argv.slice(1);
const { build } = await import(pathToFileURL(path.join(tools, "node_modules/rolldown/dist/index.mjs")).href);
const { transform } = await import(pathToFileURL(path.join(tools, "node_modules/lightningcss/node/index.mjs")).href);
const { sourceHash } = await import(pathToFileURL(path.join(pkg, "src/app-files.js")).href);
const hash = sourceHash(path.join(pkg, "app"), path.join(pkg, "src"));
const root = path.join(pkg, "app/build");
const out = path.join(root, hash);
const js = path.join(out, "_app/immutable/js");
fs.mkdirSync(path.join(out, "_app/immutable/css"), { recursive: true });
const result = await build({ input: { compare: path.join(pkg, "src/compare.js") }, platform: "browser", write: true,
  output: { dir: js, format: "esm", minify: true, entryFileNames: "[name]-[hash].js", chunkFileNames: "[name]-[hash].js" } });
const entry = result.output.find((item) => item.type === "chunk" && item.isEntry).fileName;
const css = Buffer.concat(["a2ui.css", "compare.css"].map((name) => fs.readFileSync(path.join(pkg, "src", name))));
const small = Buffer.from(transform({ filename: "compare.css", code: css, minify: true }).code);
const cssName = `compare-${createHash("sha256").update(small).digest("hex").slice(0, 8)}.css`;
fs.writeFileSync(path.join(out, "_app/immutable/css", cssName), small);
let page = fs.readFileSync(path.join(pkg, "src/compare.html"), "utf8");
const links = '<link rel="stylesheet" href="/_walkr/compare/a2ui.css">\n  <link rel="stylesheet" href="/_walkr/compare/compare.css">';
const script = '<script type="module" src="/_walkr/compare/app.js"></script>';
if (!page.includes(links) || !page.includes(script)) throw new Error("compare.html has another head; update the nofw build of walkr_phone.py");
page = page.replace(links, `<link rel="stylesheet" href="/_walkr/compare/_app/immutable/css/${cssName}">`)
  .replace(script, `<script type="module" src="/_walkr/compare/_app/immutable/js/${entry}"></script>`);
fs.writeFileSync(path.join(out, "200.html"), page);
const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => e.isDirectory() ? walk(path.join(dir, e.name)) : [path.join(dir, e.name)]);
for (const file of walk(path.join(out, "_app"))) {
  const raw = fs.readFileSync(file);
  fs.writeFileSync(`${file}.br`, zlib.brotliCompressSync(raw, { params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 11, [zlib.constants.BROTLI_PARAM_SIZE_HINT]: raw.length } }));
  fs.writeFileSync(`${file}.gz`, zlib.gzipSync(raw, { level: 9 }));
}
fs.writeFileSync(path.join(out, "build-meta.json"), JSON.stringify({ sourceHash: hash, version: hash }) + "\n");
fs.symlinkSync(hash, path.join(root, "current"));
console.log(JSON.stringify({ hash, entry, css: cssName, files: walk(path.join(out, "_app")).filter((f) => !/\.(br|gz)$/.test(f)).length }));
"""

Refused = measure.Refused


def live_dirs(home):
    """The folders of the live Walkr and servr state of the user `home`: a scratch folder is none of them and is in
    none of them."""
    return [home / '.human-review', home / '.local' / '.walkr', home / '.config' / 'tenant-servr',
            home / '.local' / 'state' / 'tenant-servr', home / '.local' / 'share' / 'tenant-servr']


def inside(path, folder):
    path, folder = Path(path).resolve(), Path(folder).resolve()
    return path == folder or folder in path.parents


def check_scratch(scratch, home=None):
    """The resolved scratch folder, made and marked when it is new or empty. Refuses a relative path, the root, the
    home folder, a live state folder or a folder inside one, and a folder with other content and no mark, also one
    that holds a Walkr record (server.json) of another run."""
    home = Path(home or os.path.expanduser('~')).resolve()
    if not os.path.isabs(scratch):
        raise Refused(2, f'the scratch folder must be an absolute path: {scratch}')
    folder = Path(scratch).resolve()
    if folder == Path('/') or folder == home or any(inside(folder, live) or inside(live, folder)
                                                    for live in live_dirs(home)):
        raise Refused(2, f'not a scratch folder: {folder} is or holds a live state folder of {home}')
    if folder.exists() and not folder.is_dir():
        raise Refused(2, f'not a folder: {folder}')
    if folder.is_dir() and any(folder.iterdir()) and not (folder / MARKER).is_file():
        records = [str(p) for p in folder.rglob('server.json')][:3]
        raise Refused(2, f'not a scratch folder of this script: {folder} has other content and no {MARKER}'
                         + (f' (Walkr records: {", ".join(records)})' if records else ''))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MARKER).write_text('walkr_phone.py scratch folder\n')
    return folder


def check_env(env, scratch):
    """Refuse a child environment that does not keep each state below the scratch folder."""
    for name in SCRATCH_NAMES:
        value = env.get(name)
        if not value or not os.path.isabs(value) or not inside(value, scratch):
            raise Refused(2, f'{name} is not set to a folder below the scratch folder {scratch}')
    port = env.get('HUMAN_REVIEW_PORT', '')
    if not port.isdigit() or int(port) in LIVE_PORTS or not 1024 <= int(port) <= 65535:
        raise Refused(2, f'HUMAN_REVIEW_PORT must be a free port of the run, not {port!r}')
    if env.get('HUMAN_REVIEW_BIND') != '127.0.0.1':
        raise Refused(2, 'HUMAN_REVIEW_BIND must be 127.0.0.1')
    return env


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def form_env(scratch, form, walkr_port, app):
    """The environment of the commands of one form: its own home, state and port; the shared scratch roots."""
    home = scratch / form / 'home'
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('HUMAN_REVIEW_', 'XDG_', 'SERVR_', 'WALKR_', 'PI_')) and k != 'HOME'}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'), XDG_STATE_HOME=str(home / '.local/state'),
               XDG_DATA_HOME=str(home / '.local/share'), HUMAN_REVIEW_STATE_DIR=str(home / '.human-review'),
               HUMAN_REVIEW_COMPARE_ROOT=str(scratch / 'sessions' / 'compare'),
               HUMAN_REVIEW_FEEDBACK_ROOT=str(scratch / 'sessions' / 'feedback'),
               HUMAN_REVIEW_PORT=str(walkr_port), HUMAN_REVIEW_BIND='127.0.0.1', HUMAN_REVIEW_APP='1' if app else '0',
               WALKR_SHEPRD_CONNECT='0', PYTHONDONTWRITEBYTECODE='1')
    if sys.platform == 'darwin':
        env['HUMAN_REVIEW_SWEEP_MS'] = '100'
    for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME'):
        Path(env[name]).mkdir(parents=True, exist_ok=True)
    return env


def command(args, env, scratch, stdin=None, timeout=120):
    """Run one command with a checked scratch environment; its standard output, or exit 3 with its error."""
    check_env(env, scratch)
    done = subprocess.run(args, env=env, input=stdin, capture_output=True, text=True, timeout=timeout,
                          cwd=env['HOME'])
    if done.returncode != 0:
        raise Refused(3, f'{" ".join(map(str, args[:3]))} exit {done.returncode}: {done.stderr.strip()[-400:]}')
    return done.stdout


def option_html(label, color, rows):
    """A made-up HTML preview of the size of a real option (about 10 KB)."""
    cells = ''.join(f'<tr><td>Row {i}</td><td>Value {i * 7 % 13}</td><td>Note {label} {i}</td></tr>' for i in range(rows))
    return ('<!doctype html><html><head><style>body{font:15px system-ui;margin:16px;color:#222}'
            f'.card{{border:2px solid {color};border-radius:10px;padding:14px;margin:10px 0}}'
            'table{border-collapse:collapse;width:100%}td{border-bottom:1px solid #ddd;padding:4px}</style></head>'
            f'<body><h1>Layout {label}</h1><div class="card"><h2>Summary</h2><p>{"A made-up option text. " * 30}</p>'
            f'</div><div class="card"><table>{cells}</table></div>'
            f'<svg width="320" height="120"><rect x="10" y="10" width="300" height="100" fill="{color}"/></svg>'
            '</body></html>')


def make_sessions(env, scratch, package):
    items = []
    for i in range(6):
        if i % 2 == 0:
            items.append({'itemId': f'part-{i}', 'kind': 'component', 'title': f'Made-up component {i}',
                          'summary': 'A made-up chunk of a page.', 'actions': 'accept-revise',
                          'preview': {'format': 'html', 'content': option_html(f'P{i}', '#4a7', 20)}})
        else:
            items.append({'itemId': f'choice-{i}', 'kind': 'decision', 'title': f'Made-up decision {i}',
                          'actions': 'submit-revise', 'recommended': 'opt-1', 'options': [
                              {'optionId': 'opt-1', 'label': 'First way', 'summary': 'The first made-up way.',
                               'explanation': 'A made-up reason. ' * 10,
                               'overview': {'format': 'html', 'content': option_html(f'D{i}', '#a47', 8)}},
                              {'optionId': 'opt-2', 'label': 'Second way', 'summary': 'The second way.',
                               'expandable': True}]})
    feedback = {'actionId': 'measure-feedback-1', 'workflow': 'component-review', 'title': 'Made-up review',
                'brief': 'A made-up Feedback session for the measure.', 'items': items}
    compare = {'actionId': 'measure-compare-1', 'workflow': 'cfn-options', 'title': 'Made-up page layouts',
               'brief': 'Three made-up layouts for the measure of the Compare page.',
               'options': [{'optionId': f'option-{n}', 'label': f'Layout {n}', 'summary': f'Made-up layout {n}.',
                            'format': 'html', 'content': option_html(n, color, 60)}
                           for n, color in (('a', '#36c'), ('b', '#c63'), ('c', '#3a6'))]}
    node = shutil.which('node', path=env.get('PATH'))
    for program, body in (('walkr-feedback.js', feedback), ('walkr-compare.js', compare)):
        command([node, str(package / 'src' / program), '--here', 'create', '-'], env, scratch, json.dumps(body))


def open_page(env, scratch, package, form):
    node = shutil.which('node', path=env.get('PATH'))
    out = command([node, str(package / 'src' / 'walkr-compare.js'), '--here', 'open'], env, scratch).strip()
    match = PAGE.fullmatch(out.splitlines()[-1].strip())
    if not match or match.group(1) != env['HUMAN_REVIEW_PORT']:
        raise Refused(3, f'{form}: walkr-compare open gave no page of port {env["HUMAN_REVIEW_PORT"]}')
    return match.group(2)


def nofw_package(scratch, env):
    """A copy of the Walkr package (src and the app source, no build, no dependencies) with the no-framework build."""
    copy = scratch / 'nofw-package'
    if copy.exists():
        raise Refused(2, f'{copy} exists from an earlier run; use a new scratch folder')
    shutil.copytree(WALKR / 'src', copy / 'src')
    shutil.copy2(WALKR / 'package.json', copy / 'package.json')
    shutil.copytree(WALKR / 'app', copy / 'app', ignore=shutil.ignore_patterns('node_modules', 'build', '.svelte-kit'))
    node = shutil.which('node', path=env.get('PATH'))
    info = json.loads(command([node, '--input-type=module', '-e', NOFW_BUILD, str(copy), str(WALKR / 'app')],
                              env, scratch).strip().splitlines()[-1])
    return copy, info


def check_app_build(env, scratch):
    """The app form needs a valid build of this checkout (walkr build); the script builds nothing in the checkout."""
    script = ('const m = await import(process.argv[1]); const b = m.loadBuild(m.BUILD_ROOT + "/current", '
              '{ root: m.BUILD_ROOT, expectedHash: m.sourceHash() }); console.log(b.sourceHash, b.files.size)')
    node = shutil.which('node', path=env.get('PATH'))
    try:
        return command([node, '--input-type=module', '-e', script, (WALKR / 'src' / 'app-files.js').as_uri()],
                       env, scratch).split()
    except Refused as error:
        raise Refused(2, f'no valid app build in {WALKR / "app/build/current"}: run walkr build first ({error})')


def start_servr(env, scratch, port):
    command([sys.executable, str(SERVR), 'setup', '--port', str(port), '--key-store', 'file', '--no-public-origin'],
            env, scratch)
    command([sys.executable, str(SERVR), 'start'], env, scratch, timeout=60)


def servr_cookie(env, port):
    saved = os.environ.get('XDG_CONFIG_HOME'), os.environ.get('HOME')
    os.environ['XDG_CONFIG_HOME'], os.environ['HOME'] = env['XDG_CONFIG_HOME'], env['HOME']
    try:
        user, key = phone.admin_login()
        return phone.session_cookie('127.0.0.1', port, f'http://127.0.0.1:{port}', user, key)
    finally:
        for name, value in zip(('XDG_CONFIG_HOME', 'HOME'), saved):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def retire_walkr_state(env, scratch):
    """Let the Mac server exit on its next sweep. A detached PID may already belong to another process."""
    check_env(env, scratch)
    state = Path(env['HUMAN_REVIEW_STATE_DIR'])
    if state != Path(env['HOME']) / '.human-review' or state.resolve() != state or not state.is_dir():
        return
    state.rename(state.with_name(f'{state.name}.stopped-{os.urandom(8).hex()}'))
    # Wait for the form's own port, not a PID or port from a possibly stale record.
    port = int(env['HUMAN_REVIEW_PORT'])
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            socket.create_connection(('127.0.0.1', port), timeout=0.2).close()
        except ConnectionRefusedError:
            return
        time.sleep(0.05)
    print(f'walkr_phone: the scratch Walkr server on port {port} did not stop in 3 seconds', file=sys.stderr)


def stop(env, scratch, servr):
    """Stop the scratch servr (with --keep-walkr) and the scratch Walkr server of one form; never a live server."""
    if servr:
        try:
            command([sys.executable, str(SERVR), 'off', '--keep-walkr'], env, scratch, timeout=60)
        except (Refused, subprocess.TimeoutExpired) as error:
            print(f'walkr_phone: servr off: {error}', file=sys.stderr)
    if sys.platform == 'darwin':
        try:
            retire_walkr_state(env, scratch)
        except (Refused, OSError, RuntimeError, ValueError) as error:
            print(f'walkr_phone: cannot stop scratch Walkr: {error}', file=sys.stderr)
        return
    record = Path(env['HUMAN_REVIEW_STATE_DIR']) / 'server.json'
    try:
        pid = json.loads(record.read_text())['pid']
        if type(pid) is not int or not 1 < pid < 2**31:
            return
        cmdline = Path(f'/proc/{pid}/cmdline').read_bytes().decode(errors='replace')
        environ = Path(f'/proc/{pid}/environ').read_bytes().decode(errors='replace').split('\0')
    except (OSError, ValueError, TypeError, KeyError):
        return
    if 'server-entry.js' in cmdline and f'HUMAN_REVIEW_STATE_DIR={env["HUMAN_REVIEW_STATE_DIR"]}' in environ:
        os.kill(pid, signal.SIGTERM)


class Plan:
    """The scratch servers of one run: for each form the Walkr origin and page path, and the servr origin."""

    def __init__(self):
        self.forms = {}

    def origins(self):
        return sorted({f'127.0.0.1:{form[key]}' for form in self.forms.values() for key in ('walkr', 'servr')
                       if form.get(key)})

    def refuse(self, url):
        """True for a request that the browser must not send: another address than a scratch server, or a state
        path outside /_walkr/ of a scratch servr."""
        if url.startswith(('data:', 'about:', 'blob:')):
            return False
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'ws') or parts.netloc not in self.origins():
            return True
        servr_ports = {str(form.get('servr')) for form in self.forms.values()}
        path = phone.folded(url)
        return str(parts.port) in servr_ports and path.startswith(measure.STATE_PATHS) and not path.startswith('/_walkr/')


def view_extra(browser, sid):
    """From the events of the last view: the build files that went to the network, the answers from the cache and
    the encoding of each build file."""
    cached, urls, network, encodings = set(), {}, {}, {}
    for event in browser.events:
        if event.get('sessionId') != sid:
            continue
        p, method = event.get('params', {}), event.get('method')
        if method == 'Network.requestWillBeSent':
            urls[p['requestId']] = p['request']['url']
        elif method == 'Network.requestServedFromCache':
            cached.add(p['requestId'])
        elif method == 'Network.responseReceived':
            response = p['response']
            if response.get('fromDiskCache') or response.get('fromPrefetchCache'):
                cached.add(p['requestId'])
            network[p['requestId']] = response.get('status')
            headers = {k.lower(): v for k, v in (response.get('headers') or {}).items()}
            encodings[p['requestId']] = headers.get('content-encoding', 'identity')
    app = [rid for rid, url in urls.items() if urlsplit(url).path.startswith(APP_PATH)]
    return {'app_requests': sum(1 for rid in app if rid not in cached and rid in network),
            'app_cached': sum(1 for rid in app if rid in cached),
            'app_encodings': sorted({encodings.get(rid, '-') for rid in app if rid not in cached})}


SECRET_PART = re.compile(r'[0-9a-f]{64}')


def short(url, origin):
    """A request address for the waterfall and the --json view data: the path on the origin of the view, the page
    secret as `<secret>`."""
    text = url[len(origin):] if url.startswith(origin) else url
    return SECRET_PART.sub('<secret>', text.split('#')[0])


def view_waterfall(browser, sid, origin):
    """From the events of the last view: each request in the order of its start, with the times in ms from the page
    request, its bytes on the wire and the request or script that started it."""
    rows, order, start = {}, [], None
    for event in browser.events:
        if event.get('sessionId') != sid:
            continue
        p, method = event.get('params', {}), event.get('method')
        rid = p.get('requestId')
        if method == 'Network.requestWillBeSent' and p['request']['url'].startswith('http'):
            if start is None and p.get('type') == 'Document':
                start = p['timestamp']
            initiator = p.get('initiator') or {}
            by, stack = initiator.get('url'), initiator.get('stack')
            while not by and stack:
                by = next((f['url'] for f in stack.get('callFrames', []) if f.get('url')), None)
                stack = stack.get('parent')
            if rid not in rows:
                order.append(rid)
            rows[rid] = {'path': short(p['request']['url'], origin), 'type': p.get('type'),
                         'by': f"{initiator.get('type')}:{short(by, origin) if by else '-'}",
                         'start': p['timestamp'], 'headers': None, 'end': None, 'bytes': 0, 'cache': False}
        elif rid in rows and method == 'Network.responseReceived':
            rows[rid]['headers'] = p['timestamp']
            rows[rid]['status'] = p['response'].get('status')
            if p['response'].get('fromDiskCache') or p['response'].get('fromPrefetchCache'):
                rows[rid]['cache'] = True
        elif rid in rows and method == 'Network.requestServedFromCache':
            rows[rid]['cache'] = True
        elif rid in rows and method == 'Network.loadingFinished':
            rows[rid]['end'], rows[rid]['bytes'] = p['timestamp'], p.get('encodedDataLength', 0)
        elif rid in rows and method == 'Network.loadingFailed':
            rows[rid]['end'], rows[rid]['failed'] = p['timestamp'], p.get('errorText')
    since = lambda stamp: None if stamp is None or start is None else round((stamp - start) * 1000)
    out = [{**row, 'start': since(row['start']), 'headers': since(row['headers']), 'end': since(row['end'])}
           for row in (rows[rid] for rid in order)]
    return sorted(out, key=lambda row: (row['start'] is None, row['start'] or 0))


def waterfall_text(raw, report_time):
    """The waterfall file: for each form, profile and path, the first view of the run with the median LCP."""
    lines = [f'Walkr Compare page, first-view waterfall: {report_time}. Times in ms from the page request; '
             f'"by" is the DevTools initiator (type:file).']
    for key, runs in raw.items():
        views = sorted((run['first'] for run in runs if run['first'].get('waterfall')), key=lambda v: v['lcp'])
        if not views:
            continue
        chosen = views[(len(views) - 1) // 2]
        entries = ', '.join(f'{t} ms {size} px {el}' for t, size, el in chosen.get('lcp_entries', []))
        lines += ['', f"{key}: LCP {chosen['lcp']}, FCP {chosen['fcp']}, {len(chosen['waterfall'])} requests",
                  f"LCP entries: {entries or '-'}",
                  f"{'start':>6} {'headers':>7} {'end':>6} {'bytes':>7}  {'type':10} path  <-  by"]
        for row in chosen['waterfall']:
            note = ' (cache)' if row['cache'] else (f" (failed: {row['failed']})" if row.get('failed') else '')
            lines.append(f"{row['start']!s:>6} {row['headers']!s:>7} {row['end']!s:>6} {row['bytes']:>7}  "
                         f"{(row['type'] or '-'):10} {row['path']}{note}  <-  {row['by']}")
    return '\n'.join(lines) + '\n'


def run_form(browser, origin, path, profile, cookie, accept, window, waterfall=False):
    """One run of one form: a new browser context, the first view and the repeat view."""
    context = browser.call('Target.createBrowserContext', disposeOnDetach=True)['browserContextId']
    target = browser.call('Target.createTarget', url='about:blank', browserContextId=context)['targetId']
    try:
        sid = browser.call('Target.attachToTarget', targetId=target, flatten=True)['sessionId']
        browser.call('Emulation.setFocusEmulationEnabled', sid, enabled=True)
        if profile == 'phone':
            browser.call('Emulation.setDeviceMetricsOverride', sid, **phone.VIEW)
            browser.call('Emulation.setTouchEmulationEnabled', sid, enabled=True, maxTouchPoints=phone.TOUCH_POINTS)
            browser.call('Emulation.setUserAgentOverride', sid, userAgent=phone.UA, platform=phone.PLATFORM)
            browser.call('Emulation.setCPUThrottlingRate', sid, rate=phone.CPU)
            browser.call('Network.emulateNetworkConditions', sid, offline=False, latency=phone.LATENCY_MS,
                         downloadThroughput=phone.DOWN_BPS, uploadThroughput=phone.UP_BPS)
        else:
            browser.call('Emulation.setDeviceMetricsOverride', sid, **DESKTOP)
        browser.call('Network.setCacheDisabled', sid, cacheDisabled=False)
        if accept:
            browser.call('Network.setExtraHTTPHeaders', sid, headers={'Accept-Encoding': accept})
        if cookie and browser.call('Network.setCookie', sid, **cookie).get('success') is False:
            raise Refused(3, 'the browser did not take the session cookie')
        browser.call('Page.addScriptToEvaluateOnNewDocument', sid, source=phone.OBSERVERS)
        browser.call('Page.addScriptToEvaluateOnNewDocument', sid, source=LCP_ELEMENTS)
        browser.call('Page.navigate', sid, url='data:text/html,<p>start</p>')
        browser.wait(1.0)
        views = {}
        for name in ('first', 'repeat'):
            result = phone.view(browser, sid, origin, origin + path, window)
            if result['status'] != 200 or result['path'] != path:
                raise Refused(3, f'{origin}: the page answered {result["status"]} at another path')
            result.update(view_extra(browser, sid))
            read = browser.call('Runtime.evaluate', sid, expression='JSON.stringify(window.__lcpEls ?? [])',
                                returnByValue=True)
            result['lcp_entries'] = json.loads(read['result']['value'])
            if waterfall and name == 'first':
                result['waterfall'] = view_waterfall(browser, sid, origin)
            result['app_bytes'] = sum(f['bytes'] for f in result['files'] if f['path'].startswith(APP_PATH))
            # The --json file keeps the view data: the page secret shows there as `<secret>` too.
            result['path'] = short(result['path'], origin)
            for entry in result['files']:
                entry['path'] = short(entry['path'], origin)
            views[name] = result
        return views
    finally:
        browser.call('Target.closeTarget', targetId=target)
        browser.call('Target.disposeBrowserContext', browserContextId=context)


KEYS = ('lcp', 'fcp', 'tbt', 'requests', 'bytes', 'app_bytes', 'elements', 'app_requests', 'answers_304')


def summarize(raw):
    rows = []
    for key, runs in raw.items():
        form, profile, path = key.split('/')
        for name in ('first', 'repeat'):
            row = {'form': form, 'profile': profile, 'path': path, 'view': name}
            for k in KEYS:
                values = [run[name][k] for run in runs if run[name].get(k) is not None]
                row[k] = round(statistics.median(values)) if values else None
                row[k + '_spread'] = [min(values), max(values)] if values else None
            row['app_encodings'] = sorted({e for run in runs for e in run[name]['app_encodings']})
            rows.append(row)
    return rows


def find(rows, form, profile, path, view):
    return next((r for r in rows if (r['form'], r['profile'], r['path'], r['view']) == (form, profile, path, view)),
                None)


def acceptance(rows):
    """The marks of the acceptance table, each as (mark, measured, limit, pass)."""
    marks = []

    def mark(name, value, limit, ok):
        marks.append({'mark': name, 'value': value, 'limit': limit, 'pass': None if value is None else ok})

    for profile in ('phone', 'desktop'):
        app_d, cls_d = find(rows, 'app', profile, 'direct', 'first'), find(rows, 'classic', profile, 'direct', 'first')
        app_s, cls_s = find(rows, 'app', profile, 'servr', 'first'), find(rows, 'classic', profile, 'servr', 'first')
        app_r = find(rows, 'app', profile, 'direct', 'repeat')
        cls_r = find(rows, 'classic', profile, 'direct', 'repeat')
        if app_d:
            mark(f'{profile}: first visit, own port, bytes on the wire', app_d['bytes'], 100_000,
                 app_d['bytes'] is not None and app_d['bytes'] <= 100_000)
        if app_s and cls_s:
            mark(f'{profile}: first visit, through servr, bytes on the wire', app_s['bytes'], cls_s['bytes'],
                 app_s['bytes'] <= cls_s['bytes'])
        if app_r:
            mark(f'{profile}: repeat visit, requests for build files', app_r['app_requests'], 0,
                 app_r['app_requests'] == 0)
        if app_r and cls_r:
            mark(f'{profile}: repeat visit, bytes on the wire', app_r['bytes'], cls_r['bytes'],
                 app_r['bytes'] <= cls_r['bytes'])
        if profile == 'phone' and app_d and cls_d:
            mark('phone: first-view LCP (own port)', app_d['lcp'], round(cls_d['lcp'] * 1.1),
                 app_d['lcp'] <= cls_d['lcp'] * 1.1)
            mark('phone: total blocking time (own port)', app_d['tbt'], cls_d['tbt'], app_d['tbt'] <= cls_d['tbt'])
    return marks


def table(report):
    lines = [f"Walkr Compare page: {report['time']}, {report['browser']}, median of {report['runs']} runs "
             f"(spread min-max), window {report['window']} s",
             f"{'form':8} {'profile':8} {'path':7} {'view':7} {'LCP':>6} {'FCP':>6} {'TBT':>5} {'req':>4} "
             f"{'bytes':>8} {'_app B':>7} {'elem':>5} {'_app net':>8} {'304':>4}  bytes spread"]
    for r in report['rows']:
        lines.append(f"{r['form']:8} {r['profile']:8} {r['path']:7} {r['view']:7} {r['lcp']!s:>6} {r['fcp']!s:>6} "
                     f"{r['tbt']!s:>5} {r['requests']!s:>4} {r['bytes']!s:>8} {r['app_bytes']!s:>7} {r['elements']!s:>5} "
                     f"{r['app_requests']!s:>8} {r['answers_304']!s:>4}  {r['bytes_spread']}")
    lines.append('')
    for m in report['marks']:
        state = 'pass' if m['pass'] else ('miss' if m['pass'] is False else 'not measured')
        lines.append(f"{m['mark']}: {m['value']} (limit {m['limit']}): {state}")
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('--cdp', required=True, help='host:port of the DevTools endpoint, a loopback address')
    parser.add_argument('--scratch', required=True, help='a new, empty or marked scratch folder')
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--window', type=float, default=3.0, help='seconds after the load event (default 3)')
    parser.add_argument('--profiles', default='phone,desktop')
    parser.add_argument('--paths', default='direct,servr')
    parser.add_argument('--json', help='write the report with each view to this file')
    parser.add_argument('--waterfall', help='write the request waterfall of each first view to this file')
    args = parser.parse_args(argv)
    profiles, paths = args.profiles.split(','), args.paths.split(',')
    envs, plan, started = {}, Plan(), []
    try:
        cdp_host, _, cdp_port = args.cdp.rpartition(':')
        if cdp_host not in map(phone.bracket, measure.LOOPBACK) or not (
                cdp_port.isascii() and cdp_port.isdigit() and 1 <= int(cdp_port) <= 65535):
            raise Refused(2, f'not a loopback DevTools address with a port 1 to 65535: {args.cdp}')
        if int(cdp_port) == 9222:
            raise Refused(2, f'refusing DevTools port 9222: {args.cdp}')
        if args.runs < 1 or args.window < 0 or not set(profiles) <= {'phone', 'desktop'} or not set(paths) <= {
                'direct', 'servr'}:
            raise Refused(2, '--runs at least 1, --profiles phone,desktop, --paths direct,servr')
        scratch = check_scratch(args.scratch)
        for form in FORMS:
            envs[form] = form_env(scratch, form, free_port(), app=form != 'classic')
            check_env(envs[form], scratch)
        app_build = check_app_build(envs['app'], scratch)
        nofw, nofw_info = nofw_package(scratch, envs['nofw'])
        packages = {'classic': WALKR, 'app': WALKR, 'nofw': nofw}
        make_sessions(envs['classic'], scratch, WALKR)
        for form in FORMS:
            started.append(form)
            plan.forms[form] = {'walkr': int(envs[form]['HUMAN_REVIEW_PORT']),
                                'page': open_page(envs[form], scratch, packages[form], form)}
            if 'servr' in paths:
                plan.forms[form]['servr'] = free_port()
                start_servr(envs[form], scratch, plan.forms[form]['servr'])
                plan.forms[form]['cookie'] = servr_cookie(envs[form], plan.forms[form]['servr'])
        guard = SOCKET_GUARD % json.dumps(plan.origins())
        browser = phone.Browser(cdp_host.strip('[]'), int(cdp_port), refuse=plan.refuse, guard=guard)
        raw = {}
        try:
            for index in range(args.runs):
                order = FORMS[index % 3:] + FORMS[:index % 3]
                for profile in profiles:
                    for path in paths:
                        for form in order:
                            port = plan.forms[form]['walkr' if path == 'direct' else 'servr']
                            cookie = plan.forms[form].get('cookie') if path == 'servr' else None
                            accept = 'br, gzip' if path == 'direct' else None
                            raw.setdefault(f'{form}/{profile}/{path}', []).append(run_form(
                                browser, f'http://127.0.0.1:{port}', plan.forms[form]['page'], profile, cookie,
                                accept, args.window, waterfall=bool(args.waterfall)))
                print(f'walkr_phone: run {index + 1} of {args.runs} done', file=sys.stderr, flush=True)
        finally:
            browser.socket.close()
    except Refused as refusal:
        print(f'walkr_phone: {refusal}', file=sys.stderr)
        return refusal.code
    except (OSError, http.client.HTTPException, RuntimeError, ValueError, KeyError,
            subprocess.TimeoutExpired) as error:
        print(f'walkr_phone: {type(error).__name__}: {error}', file=sys.stderr)
        return 3
    finally:
        for form in started:
            stop(envs[form], Path(args.scratch).resolve(), 'servr' in paths)
    rows = summarize(raw)
    report = {'time': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'browser': browser.version.get('Browser'),
              'runs': args.runs, 'window': args.window, 'load': os.getloadavg(), 'app_build': app_build,
              'nofw_build': nofw_info, 'rows': rows, 'marks': acceptance(rows)}
    if args.json:
        Path(args.json).write_text(json.dumps({**report, 'views': raw}, indent=1) + '\n')
    if args.waterfall:
        Path(args.waterfall).write_text(waterfall_text(raw, report['time']))
    print(table(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""The other host of the Configuratr page and the snapshot of this page in the artifactr store.

Each Servr reads and writes only its own files; a public request never reaches another host. Two optional keys of
the `configuratr` object of the servr config (see `settings`):

- `hosts`: a list of the other hosts, each {"name": ..., "url": ...} (a link to the Configuratr page of that Servr)
  or {"name": ..., "snapshot": <slug>} (a link to the snapshot artifact of that host in the store of this Servr, with
  the time of the snapshot). The page header shows each one on each address.
- `snapshot`: the slug of the artifact that this host replaces with each new snapshot.

A snapshot is the read-only render of the page (configuratr_page.render with no edit control) as one self-contained
HTML file: the style sheets of the page inline, no script, and two <meta> lines with the host name and the UTC time of
the snapshot. `artifactr upload --replace` keeps the created time of an artifact, so the page that links to the
snapshot reads the time from those <meta> lines, in its own store, with the store code of servr (`snapshot_facts`).
Only a write route of the local address runs the upload (`take`): the program artifactr of this package, as an argument
list with no shell and a time limit. A GET of the page runs no command. Python 3 standard library only.
"""
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

import artifactr_store as store_lib
import configuratr_page as page

HOSTS_KEY = 'hosts'
SNAPSHOT_KEY = 'snapshot'
HOSTS_MAX = 4
NAME = re.compile(r'[^\x00-\x1f\x7f<>&"\']{1,40}')
URL_MAX = 300
ARTIFACTR = Path(__file__).resolve().parents[1] / 'skills' / 'artifactr' / 'scripts' / 'artifactr'
UPLOAD_TIMEOUT = 120
LOCK = threading.Lock()
# The <meta> lines of a snapshot file: the time as YYYY-MM-DDTHH:MM:SSZ (UTC) and the host name.
TIME_META = 'configuratr-snapshot-time'
HOST_META = 'configuratr-snapshot-host'
TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z')
META_LINE = re.compile(r'<meta name="(' + TIME_META + '|' + HOST_META + r')" content="([^"<>]{1,80})">')
META_HEAD = 4096
RECORD = 'configuratr-snapshot.json'
# The style sheets of the page, in the order of the page head. A snapshot holds them inline: the viewer of an
# artifact has an opaque origin, so it cannot load /static/.
STYLES = ('theme.css', 'index.css', 'configuratr.css', 'configuratr-look.css')
WEB = Path(__file__).resolve().parent / 'web'
# The fixed text of each exit status of artifactr (its docstring): no byte of the output of the child goes to a page.
EXITS = {2: 'artifactr refused the upload (exit 2), for example an unknown slug or a file that is too large.',
         3: 'the artifactr store did not answer (exit 3), for example the remote host of the store is down.',
         5: 'the secret scan of artifactr stopped the upload (exit 5).'}


def e(value):
    return html.escape('' if value is None else str(value))


# ---------------------------------------------------------------------------
# The config
# ---------------------------------------------------------------------------
def valid_url(value):
    """True for an absolute http: or https: address with a host name and no user part, space or control character."""
    if not isinstance(value, str) or not 0 < len(value) <= URL_MAX or re.search(r'[\x00-\x20\x7f]', value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ('http', 'https') and bool(parts.hostname) and '@' not in parts.netloc


def valid_slug(value):
    return isinstance(value, str) and store_lib.SLUG.fullmatch(value) is not None


def settings(config):
    """{'hosts': [{name, url} or {name, snapshot}], 'snapshot': slug or None, 'note': text}: the keys `hosts` and
    `snapshot` of the `configuratr` object. A bad value is not used, and `note` says so; it never stops the server."""
    section = (config or {}).get(page.CONFIG_KEY)
    out, notes = {'hosts': [], 'snapshot': None, 'note': ''}, []
    if not isinstance(section, dict):
        return out  # configuratr_page.places notes a section that is not an object.
    hosts = section.get(HOSTS_KEY)
    if hosts is not None and not isinstance(hosts, list):
        notes.append(f'{page.CONFIG_KEY}.{HOSTS_KEY} is not a list; the page shows no other host.')
        hosts = []
    for number, host in enumerate(hosts or []):
        where = f'{page.CONFIG_KEY}.{HOSTS_KEY}[{number}]'
        if number >= HOSTS_MAX:
            notes.append(f'{page.CONFIG_KEY}.{HOSTS_KEY} holds more than {HOSTS_MAX} hosts; the page shows the first '
                         f'{HOSTS_MAX}.')
            break
        if not isinstance(host, dict) or set(host) - {'name', 'url', 'snapshot'}:
            notes.append(f'{where} is not an object with name and url or snapshot; it is not used.')
            continue
        name = host.get('name')
        if not isinstance(name, str) or not NAME.fullmatch(name) or name != name.strip():
            notes.append(f'{where}.name is not a name of 1 to 40 characters; the host is not used.')
            continue
        if ('url' in host) == ('snapshot' in host):
            notes.append(f'{where} needs one of url and snapshot; it is not used.')
        elif 'url' in host and not valid_url(host['url']):
            notes.append(f'{where}.url is not an absolute http: or https: address; it is not used.')
        elif 'snapshot' in host and not valid_slug(host['snapshot']):
            notes.append(f'{where}.snapshot is not an artifact slug; it is not used.')
        else:
            out['hosts'].append({'name': name, **({'url': host['url']} if 'url' in host
                                                  else {'snapshot': host['snapshot']})})
    slug = section.get(SNAPSHOT_KEY)
    if slug is not None:
        if valid_slug(slug):
            out['snapshot'] = slug
        else:
            notes.append(f'{page.CONFIG_KEY}.{SNAPSHOT_KEY} is not an artifact slug; a save makes no snapshot.')
    out['note'] = ' '.join(notes)
    return out


# ---------------------------------------------------------------------------
# The page header: the other hosts (a GET reads files only)
# ---------------------------------------------------------------------------
def snapshot_facts(store, slug):
    """{'state': 'ok'|'missing'|'archived', 'time', 'host'} of the snapshot artifact `slug` of the store `store`, from
    its meta.json and the <meta> lines at the head of its file. No command and no network."""
    meta = store_lib.artifact_meta(store, slug)
    if meta is None:
        return {'state': 'missing', 'time': None, 'host': None}
    if store_lib.archived(meta):
        return {'state': 'archived', 'time': None, 'host': None}
    raw = store_lib.read_member(store, slug, store_lib.SOURCE) or b''
    found = dict(META_LINE.findall(raw[:META_HEAD].decode('utf-8', 'replace')))
    when = found.get(TIME_META)
    return {'state': 'ok', 'time': when if when and TIME.fullmatch(when) else None, 'host': found.get(HOST_META)}


def hosts_data(hosts, store):
    """The other hosts of the band as data: {name, url} for a link to the Configuratr page of a host, or {name, slug,
    state, time} for its snapshot in this store (`snapshot_facts`). The inventory read of the app page sends it."""
    out = []
    for host in hosts:
        if 'url' in host:
            out.append({'name': host['name'], 'url': host['url']})
            continue
        facts = snapshot_facts(store, host['snapshot'])
        out.append({'name': host['name'], 'slug': host['snapshot'], 'state': facts['state'], 'time': facts['time']})
    return out


def hosts_html(hosts, store):
    """The band facts of the other hosts: a link to the Configuratr page of a host, or to its snapshot in this store
    with the time of the snapshot."""
    parts = []
    for host in hosts_data(hosts, store):
        if 'url' in host:
            parts.append(f'<span>Other host <a href="{e(host["url"])}" rel="noopener noreferrer">'
                         f'<strong>{e(host["name"])}</strong></a></span>')
            continue
        if host['state'] != 'ok':
            parts.append(f'<span>Other host <strong>{e(host["name"])}</strong>: no snapshot '
                         f'({"archived" if host["state"] == "archived" else "not in this store"})</span>')
            continue
        when = host['time'].replace('T', ' ').replace('Z', ' UTC') if host['time'] else 'time unknown'
        parts.append(f'<span>Other host <a href="/v/{e(host["slug"])}"><strong>{e(host["name"])}</strong></a> '
                     f'snapshot {e(when)}</span>')
    return ''.join(parts)


# ---------------------------------------------------------------------------
# The record of this host: the last snapshot, for the button of the local page
# ---------------------------------------------------------------------------
def record_path():
    return store_lib.state_dir() / RECORD


def read_record():
    """{'ok', 'slug', 'time', 'reason', 'good'} of the last upload of this host, or None. `good` is {'slug', 'time'}
    of the last upload that worked."""
    try:
        data = json.loads(record_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_record(answer):
    """Keep the last upload; a failed upload keeps the last good one."""
    old = read_record() or {}
    good = {'slug': answer['slug'], 'time': answer['time']} if answer['ok'] else old.get('good')
    data = {key: answer[key] for key in ('ok', 'slug', 'time', 'reason')} | {'good': good}
    path = record_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.' + RECORD + '.', suffix='.tmp')
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle)
        os.replace(temp, path)
    except OSError:
        pass


def button_facts(slug):
    """{'slug', 'last', 'error'} for the button of the local page: the configured slug, the time of the last good
    snapshot of this host, and the reason of the last upload when it failed."""
    record = read_record() or {}
    good = record.get('good') if isinstance(record.get('good'), dict) else {}
    last = good.get('time')
    error = record.get('reason') if record.get('ok') is False and isinstance(record.get('reason'), str) else None
    return {'slug': slug, 'last': last if isinstance(last, str) and TIME.fullmatch(last) else None, 'error': error}


# ---------------------------------------------------------------------------
# The snapshot file and its upload (the local write routes only)
# ---------------------------------------------------------------------------
def styles():
    parts = []
    for name in STYLES:
        try:
            parts.append((WEB / name).read_text(encoding='utf-8'))
        except OSError:
            continue
    # A </style> inside a sheet would end the element: no sheet of the page holds one, and none may.
    return '\n'.join(parts).replace('</', '<\\/')


def document(data, when):
    """The snapshot file: the read-only page of `data` with its style sheets inline and no script."""
    host = data['host']
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="{TIME_META}" content="{e(when)}">\n<meta name="{HOST_META}" content="{e(host)}">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<meta name="text-scale" content="scale">\n'
            f'<title>Configuratr snapshot of {e(host)}</title>\n<style>\n{styles()}\n</style>\n</head>\n<body>\n'
            '<header class="band"><h1 class="page-name">Configuratr snapshot</h1><p class="facts">'
            f'<span>Host <strong>{e(host)}</strong></span>'
            f'<span>Snapshot {e(when.replace("T", " ").replace("Z", " UTC"))}</span>'
            f'<span>Inventory read {e(data["time"])}</span></p></header>\n'
            + page.render(data, edit=False) + '\n</body>\n</html>\n')


def upload(path, slug, run=subprocess.run, timeout=UPLOAD_TIMEOUT):
    """(ok, slug, reason) of `artifactr upload <path> [--replace=<slug>]`. A slug that is not a full match of the slug
    rule is refused before any command runs; the `--replace=` form keeps a value that starts with `-` a value."""
    if slug is not None and not valid_slug(slug):
        return False, None, 'The snapshot slug is not an artifact slug; nothing was uploaded.'
    args = [sys.executable, '-B', str(ARTIFACTR), 'upload', str(path)]
    if slug is not None:
        args.append('--replace=' + slug)
    try:
        done = run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                   cwd=str(Path(path).parent))
    except subprocess.TimeoutExpired:
        return False, slug, f'The upload did not end in {timeout} seconds.'
    except OSError as error:
        return False, slug, f'artifactr did not start ({type(error).__name__}).'
    if done.returncode != 0:
        return False, slug, EXITS.get(done.returncode, f'artifactr failed with exit status {done.returncode}.')
    found = next((line.split(':', 1)[1].strip() for line in (done.stdout or '').splitlines()
                  if line.startswith('slug:')), None)
    if not valid_slug(found) or (slug is not None and found != slug):
        return False, slug, 'artifactr printed no slug of the snapshot.'
    return True, found, None


def take(config, inventory, log, run=subprocess.run, now=time.gmtime, wait=True):
    """Make one snapshot of this page and upload it: replace the slug of `snapshot` of the config, or with no slug
    make a new artifact. The answer: {'ok', 'slug', 'time', 'reason', 'configLine'}. One upload at a time; with
    wait=False a busy lock returns at once."""
    slug = settings(config)['snapshot']
    when = time.strftime('%Y-%m-%dT%H:%M:%SZ', now())
    if not (LOCK.acquire(timeout=UPLOAD_TIMEOUT) if wait else LOCK.acquire(blocking=False)):
        return {'ok': False, 'slug': slug, 'time': when, 'reason': 'Another snapshot is running.', 'configLine': None}
    try:
        data = page.gather(config, inventory)
        text = document(data, when)
        with tempfile.TemporaryDirectory(prefix='configuratr-snapshot-') as folder:
            path = Path(folder) / 'configuratr-snapshot.html'
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                handle.write(text)
            ok, got, reason = upload(path, slug, run)
        answer = {'ok': ok, 'slug': got, 'time': when, 'reason': reason, 'configLine': None}
        if ok and slug is None:
            answer['configLine'] = json.dumps({page.CONFIG_KEY: {SNAPSHOT_KEY: got}})
        write_record(answer)
        log(f'configuratr snapshot: slug={got or "-"} new={slug is None} ok={ok} bytes={len(text.encode())}'
            + (f' reason={reason}' if reason else ''))
        return answer
    finally:
        LOCK.release()

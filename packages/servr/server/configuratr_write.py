"""The write path of the Configuratr page: one entry of a harness settings file or of the Herdr role table at a time.

A request names a file (`pi`, `claude`, `agy` or `herdr`), a key, for some keys an entry, and a value. The server
takes the path of each file from its own config (configuratr_page.places), never from the request.

- Preview: the check of the request and the diff of the changed entry, and a version token of the file bytes. The
  diff holds the old and the new value of that entry only, never a line of another key.
- Save: the same checks, then, under one lock of this server (and the lock folder of Pi for its file): the file bytes
  must still match the token of the preview, a backup copy `<name>.bak-<UTC time>` (mode 0600) beside the file, then a
  temporary file in the same folder, `fsync`, and a rename over the file. The file is read again at the write: only
  the one entry changes, and each other entry stays as it was.

The server refuses a missing file, a link, a file that is not a JSON object, and a file whose text this module cannot
write back byte for byte (another indent or number form): a write would change other entries. It also refuses each
write for a harness that this edition of the kit leaves out (edition.harnesses): its settings file, its cell of the
Herdr table, and a reviewer slot with it, also when the file exists or names it. The version token is
an HMAC of the file bytes with a random key of this server run, so no hash of a file with secrets reaches the page.
Python 3 standard library only.
"""
import contextlib
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time

import configuratr_page as page
import edition

BODY_LIMIT = 16384
TEXT = re.compile(r'[^\x00-\x1f\x7f]{1,200}')
LIST_MAX = 200
VERSION_KEY = secrets.token_bytes(32)
WRITE_LOCK = threading.Lock()
# What replace() reads at a link or at a file that it cannot read: never equal to the old bytes, also not to None.
NOT_A_FILE = object()


class Refusal(Exception):
    """A refused request: the HTTP status, the error code and a message for the page."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def bad(message):
    return Refusal(400, 'INVALID_REQUEST', message)


def conflict(message):
    return Refusal(409, 'CONFLICT', message)


# ---------------------------------------------------------------------------
# The files
# ---------------------------------------------------------------------------
def paths(config, home=None, xdg=None):
    """{file: path} from the servr config, as the page reads them."""
    where = page.places(config, home)
    files = page.settings_files(where)
    files['herdr'] = page.models_file(where['home'], xdg)
    return files, where['home']


def serialize(data, file):
    """The JSON text of `data` as the harnesses write it: an indent of 2, raw non-ASCII text; agy also writes <, > and &
    as escapes."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    if file == 'agy':
        for char in '<>&  ':
            text = text.replace(char, f'\\u{ord(char):04x}')
    return text


def reject_constant(value):
    raise ValueError('A JSON number must be finite.')


def load(path, file):
    """(bytes, object, final newline, mode) of the file at `path`, or a refusal."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise conflict('The file does not exist. This page creates no file.') from None
    except OSError:
        raise conflict('The file cannot be read.') from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise conflict('The file is a link or not a plain file. This page writes only a plain file.')
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as handle:
            raw = handle.read()
        data = json.loads(raw.decode('utf-8'), parse_constant=reject_constant)
    except (OSError, ValueError, RecursionError):
        raise conflict('The file is not valid JSON.') from None
    if not isinstance(data, dict):
        raise conflict('The file is not a JSON object.')
    newline = '\n' if raw.endswith(b'\n') else ''
    if (serialize(data, file) + newline).encode('utf-8') != raw:
        raise conflict('The file has a form that this page cannot write back unchanged (indent, spacing or number '
                       'form). Edit it by hand.')
    return raw, data, newline, stat.S_IMODE(info.st_mode)


def version(path, raw):
    """The version of a preview: the real path of the target file and its bytes. A save that resolves another
    target (the `pi` launcher selects another profile) or reads other bytes gets another version."""
    mac = hmac.new(VERSION_KEY, digestmod=hashlib.sha256)
    for part in (os.fsencode(os.path.realpath(path)), raw):
        mac.update(len(part).to_bytes(8, 'big'))
        mac.update(part)
    return mac.hexdigest()


# ---------------------------------------------------------------------------
# The check of a request
# ---------------------------------------------------------------------------
def text_value(value, name):
    if type(value) is not str or not TEXT.fullmatch(value) or value != value.strip():
        raise bad(f'{name} must be a text of 1 to 200 characters with no control character and no outer space.')
    return value


def check_value(spec, value, current, name):
    kind = spec[0]
    if kind == 'bool':
        if type(value) is not bool:
            raise bad(f'{name} must be true or false.')
    elif kind == 'int':
        low, high = spec[1], spec[2]
        if type(value) is not int or not low <= value <= high:
            raise bad(f'{name} must be a whole number from {low} to {high}.')
    elif kind == 'choice':
        if type(value) is not str or (value not in spec[1] and value != current):
            raise bad(f'{name} must be one of: {", ".join(spec[1])}.')
    elif kind == 'text':
        text_value(value, name)
    elif kind == 'list':
        if type(value) is not list or not 1 <= len(value) <= LIST_MAX:
            raise bad(f'{name} must be a list of 1 to {LIST_MAX} texts.')
        for item in value:
            text_value(item, f'Each item of {name}')
        if len(set(value)) != len(value):
            raise bad(f'{name} holds an item twice.')
        # A list of known names (defaultTools): each item is a name, +name or -name of spec[1], or an item that the
        # file holds now.
        if len(spec) > 1:
            held = current if type(current) is list else []
            for item in value:
                if (item[1:] if item[0] in '+-' else item) not in spec[1] and item not in held:
                    raise bad(f'{name} takes only these names, each also as +name or -name: '
                              f'{", ".join(spec[1])}.')
    else:
        raise bad(f'{name} cannot change here.')
    return value


def check_cell(value, slot, harness=None):
    """The new value of a Herdr cell ({model, thinking?}) or slot ({harness, model, thinking?}), or None (remove).

    `harness` is the harness of a cell (from its entry); a slot names its own. For agy, spawn.py takes only the
    thinking levels of AGY_EFFORT, and no model slug that ends with another effort.
    """
    if value is None:
        return None
    if type(value) is not dict:
        raise bad('The value must be an object or null.')
    keys = {'harness', 'model', 'thinking'} if slot else {'model', 'thinking'}
    if set(value) - keys:
        raise bad(f'The value may hold only: {", ".join(sorted(keys))}.')
    out = {}
    if slot:
        kept = edition.harnesses()
        if isinstance(value.get('harness'), str) and value['harness'] in page.HARNESS_LABELS and \
                value['harness'] not in kept:
            raise bad(page.not_in_edition(value['harness']))
        if value.get('harness') not in kept:
            raise bad(f'harness must be one of: {", ".join(kept)}.')
        out['harness'] = harness = value['harness']
    out['model'] = text_value(value.get('model'), 'model')
    thinking = value.get('thinking')
    if thinking is not None:
        levels = page.AGY_EFFORT if harness == 'agy' else page.LEVELS
        if thinking not in levels:
            raise bad(f'thinking {"for agy " if harness == "agy" else ""}must be one of: {", ".join(levels)}.')
        suffix = out['model'].rsplit('-', 1)[-1]
        if harness == 'agy' and suffix in page.AGY_EFFORT and suffix != thinking:
            raise bad(f'The model {out["model"]} carries the effort {suffix}. Give thinking {suffix}, no thinking, '
                      'or a model with the effort that you want.')
        out['thinking'] = thinking
    return out


def herdr_entry(entry):
    """('cell', role, harness) or ('slot', number) of an entry text: `<role>.<harness>` or `slot.<n>`."""
    if type(entry) is not str:
        raise bad('The Herdr table needs an entry: <role>.<harness> or slot.<1-4>.')
    first, _, second = entry.partition('.')
    if first == 'slot' and second in page.HERDR_SLOTS:
        return ('slot', second)
    if first in page.HERDR_ROLES and second in page.HARNESS_LABELS and second not in edition.harnesses():
        raise bad(page.not_in_edition(second))
    if first in page.HERDR_ROLES and second in edition.harnesses():
        return ('cell', first, second)
    raise bad('The Herdr table needs an entry: <role>.<harness> or slot.<1-4>.')


def check_request(body, need_version):
    """(file, key, entry, value, version) of a request body, or a refusal. Only the keys of page.EDIT can change."""
    if set(body) - {'file', 'key', 'entry', 'value', 'version'}:
        raise bad('The body may hold only file, key, entry, value and version.')
    file, key, entry = body.get('file'), body.get('key'), body.get('entry')
    files = edition.harnesses() + ('herdr',)
    if isinstance(file, str) and file in page.HARNESS_LABELS and file not in files:
        raise bad(page.not_in_edition(file))
    if file not in files:
        raise bad(f'file must be one of: {", ".join(files)}.')
    token = body.get('version')
    if need_version and (type(token) is not str or not re.fullmatch(r'[0-9a-f]{64}', token)):
        raise bad('A save needs the version of its preview.')
    if 'value' not in body:
        raise bad('The body needs a value.')
    if file == 'herdr':
        if key != 'roles':
            raise bad('The key of the Herdr table is roles.')
        herdr_entry(entry)
        return file, key, entry, body['value'], token
    if type(key) is not str or key not in page.EDIT[file]:
        raise bad('This key cannot change on this page.')
    spec = page.EDIT[file][key]
    if spec[0] == 'levels':
        text_value(entry, 'The entry')
    elif entry is not None:
        raise bad('This key has no entries.')
    return file, key, entry, body['value'], token


# ---------------------------------------------------------------------------
# The change of one entry
# ---------------------------------------------------------------------------
def apply(data, file, key, entry, value):
    """(new object, label, old value, new value): `data` with the one entry changed; each other entry stays."""
    new = copy.deepcopy(data)
    if file == 'herdr':
        roles = new.setdefault('roles', {})
        if type(roles) is not dict:
            raise conflict('roles of the file is not an object.')
        where = herdr_entry(entry)
        if where[0] == 'slot':
            reviewer = roles.setdefault('reviewer', {})
            holder = reviewer.setdefault('slots', {}) if type(reviewer) is dict else None
            name, label = where[1], f'roles.reviewer.slots.{where[1]}'
        else:
            holder = roles.setdefault(where[1], {})
            name, label = where[2], f'roles.{where[1]}.{where[2]}'
        if type(holder) is not dict:
            raise conflict(f'The parent of {label} is not an object.')
        old = holder.get(name)
        cell = check_cell(value, where[0] == 'slot', None if where[0] == 'slot' else where[2])
        # A saved slot of a harness that this edition leaves out keeps its meaning: the page does not show it, and a
        # change of the slot would drop it. The refusal names no part of its value.
        if where[0] == 'slot' and type(old) is dict and old.get('harness') in page.HARNESS_LABELS \
                and old.get('harness') not in edition.harnesses():
            raise conflict(f'{label} is taken: it holds a harness that this edition of the kit leaves out. '
                           'Nothing changed; choose another slot.')
        if cell is None and old is None:
            return copy.deepcopy(data), label, None, None
        if cell is None:
            holder.pop(name, None)
        else:
            merged = dict(old) if type(old) is dict else {}
            merged.update(cell)
            if 'thinking' not in cell:
                merged.pop('thinking', None)
            # A slot account applies only to the harness claude (spawn.py refuses it for another harness).
            if where[0] == 'slot' and merged.get('harness') != 'claude':
                merged.pop('account', None)
            holder[name] = merged
        return new, label, old, holder.get(name)
    spec = page.EDIT[file][key]
    if spec[0] == 'levels':
        levels = new.setdefault(key, {})
        if type(levels) is not dict:
            raise conflict(f'{key} of the file is not an object.')
        old = levels.get(entry)
        if value is None and old is None:
            return copy.deepcopy(data), f'{key}.{entry}', None, None
        if value is None:
            levels.pop(entry, None)
        else:
            check_value(('choice', page.LEVELS), value, None, f'{key}.{entry}')
            levels[entry] = value
        return new, f'{key}.{entry}', old, levels.get(entry)
    old = new.get(key)
    new[key] = check_value(spec, value, old, key)
    return new, key, old, new[key]


def shown(value):
    """A value for the diff: compact JSON with the never-list scrubbed, or `(not set)`."""
    return '(not set)' if value is None else json.dumps(page.scrub(value), ensure_ascii=False)


def diff(label, old, new):
    lines = [] if old is None else [['-', f'{label}: {shown(old)}']]
    return lines + ([] if new is None else [['+', f'{label}: {shown(new)}']])


def plan(files, body, need_version):
    """The checked request, the path, the bytes, the new text and the diff of a request body."""
    file, key, entry, value, token = check_request(body, need_version)
    path = files[file]
    raw, data, newline, mode = load(path, file)
    new, label, old, now = apply(data, file, key, entry, value)
    text = (serialize(new, file) + newline).encode('utf-8')
    return {'file': file, 'path': path, 'raw': raw, 'mode': mode, 'text': text, 'token': token,
            'changed': text != raw, 'diff': diff(label, old, now) if text != raw else []}


def preview(files, home, body):
    """The answer of a preview: the diff and the version of the target file and its bytes. No file changes."""
    step = plan(files, body, need_version=False)
    return {'file': step['file'], 'path': page.shown_path(step['path'], home), 'changed': step['changed'],
            'diff': step['diff'], 'version': version(step['path'], step['raw'])}


# ---------------------------------------------------------------------------
# The write
# ---------------------------------------------------------------------------
def write_backup(path, raw):
    """A copy of the old bytes beside the file, mode 0600, never over another file."""
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    for number in range(100):
        backup = path.with_name(f'{path.name}.bak-{stamp}' + (f'-{number}' if number else ''))
        try:
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, 'wb') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        return backup
    raise conflict('No free name for the backup copy.')


def replace(path, raw, text, mode):
    """Write `text` to a temporary file in the folder of `path`, then rename it over `path` when the file still holds
    `raw` (None: there is no file; a link or a file that cannot be read is never equal to `raw`)."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            again = path.read_bytes() if not path.is_symlink() else NOT_A_FILE
        except FileNotFoundError:
            again = None
        except OSError:
            again = NOT_A_FILE
        if again != raw:
            raise conflict('The file changed during the write. Nothing changed; load the page again.')
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


@contextlib.contextmanager
def pi_lock(path):
    """The lock folder of the Pi settings manager (proper-lockfile) for the Pi settings file `path`: Pi does not write
    while it is there."""
    lock = Path(str(path) + '.lock')
    try:
        os.mkdir(lock, 0o700)
    except FileExistsError:
        raise Refusal(409, 'BUSY', 'Pi is writing its settings now. Try again in some seconds.') from None
    except OSError:
        raise conflict('The lock of the Pi settings cannot be made.') from None
    try:
        yield
    finally:
        # Pi takes over a lock folder older than 10 seconds (proper-lockfile), so it can be gone here.
        try:
            os.rmdir(lock)
        except FileNotFoundError:
            pass


def save(files, home, body):
    """The answer of a save: the diff and the backup path, or a refusal. The target file and its bytes must match the
    version of the preview, before any backup or write."""
    if not isinstance(body, dict):
        raise bad('The body must be a JSON object.')
    # The check of the request comes first: an invalid request never takes a lock.
    file = check_request(body, need_version=True)[0]
    with WRITE_LOCK, (pi_lock(files['pi']) if file == 'pi' and file in files else contextlib.nullcontext()):
        step = plan(files, body, need_version=True)
        if not hmac.compare_digest(version(step['path'], step['raw']), step['token']):
            raise conflict('The file or its profile changed after the preview. Nothing changed; load the page again.')
        answer = {'file': step['file'], 'path': page.shown_path(step['path'], home), 'changed': step['changed'],
                  'diff': step['diff'], 'backup': None}
        if not step['changed']:
            return answer
        backup = write_backup(step['path'], step['raw'])
        replace(step['path'], step['raw'], step['text'], step['mode'])
        answer['backup'] = page.shown_path(backup, home)
        return answer

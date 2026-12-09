"""The admin login of the local server: the verifier file, the hash of the key, the browser sessions and the throttle.

The CLI (`servr start`, `servr login rotate`) makes the key, writes it into a password system and then writes
the verifier file VERIFIER of the config folder: the user name, the hash algorithm with its parameters, the salt, the
hash, the store kind, the item reference, the creation time and a generation id. The file never holds the key. The
server reads only this file: it never gets the key or a credential of a store. Python 3 standard library only.

A rotate first reads the item of the verifier (the item of `pending` when that entry exists) and keeps the one
hash that fits the key of that item. Then it writes the verifier with that hash and the entry `pending` (the
parameters, the salt and the hash of the new key) with the same generation, so the server takes the stored key and
the new key while the store changes: at most two hashes. Only after a good read-back of the store does the verifier
get the new key as its active hash, no `pending` entry and a new generation. When the rotate stops between these
steps, the `pending` entry stays, and the key that the store holds works.

The server checks the stat of the file on each request that needs the login, so a new key (a new generation) ends
each session of a running server with no restart. With no valid verifier file, the server signs in nobody.

The browser sessions survive a restart in the session file SESSIONS_FILE of the state folder, mode 0600: the SHA-256
of each session id (never the id), its generation and two times. The server writes it at a login, a logout and a
cookie renewal, not at each request, and reads it at its start. A missing file, a file that is not valid, a link,
or a file of another user or another mode gives no session; the next login writes a new file.
"""
import base64
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time

USER = 'admin'
VERIFIER = 'admin-login.json'
# The local CLI token: a new one for each run of the server, in this file of the state folder. The CLI sends it in
# TOKEN_HEADER. It is not the event token: that one reaches only /events/v2.
CLI_TOKEN_FILE = 'cli-token'
TOKEN_HEADER = 'X-Tenant-Servr-Token'
# The key: 32 random bytes, written as base64url with no padding.
KEY_BYTES = 32
# scrypt: N = 2^14, r = 8, p = 1 needs 16 MiB and about 50 ms. The key has 256 random bits, so the cost only slows a
# copy of the file; it is no defence of a weak key.
SCRYPT = {'n': 2 ** 14, 'r': 8, 'p': 1, 'dklen': 32}
# A session lasts this long after its last request, and the cookie goes out again at most once in this time.
SESSION_SECONDS = 7 * 24 * 3600
COOKIE_SECONDS = 24 * 3600
# After FAILURES failed logins, each login is refused for LOCK_SECONDS.
FAILURES = 5
LOCK_SECONDS = 30
# The session file of the state folder (the folder of CLI_TOKEN_FILE), and the most bytes that the server reads of it.
SESSIONS_FILE = 'sessions.json'
SESSIONS_BYTES = 1024 * 1024
SESSION_FIELDS = {'sha256', 'generation', 'lastUse', 'lastCookie'}


def new_key():
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_BYTES)).rstrip(b'=').decode('ascii')


def b64(raw):
    return base64.b64encode(raw).decode('ascii')


def available():
    """True when this Python has hashlib.scrypt (an OpenSSL build; Apple's /usr/bin/python3 can lack it)."""
    return hasattr(hashlib, 'scrypt')


def digest(key, salt, params):
    return hashlib.scrypt(key.encode('utf-8'), salt=salt, n=params['n'], r=params['r'], p=params['p'],
                          dklen=params['dklen'], maxmem=64 * 1024 * 1024)


def hashed(key):
    """The parameters, the salt and the hash of `key`, as the fields of a verifier."""
    salt = secrets.token_bytes(16)
    return {'params': dict(SCRYPT), 'salt': b64(salt), 'hash': b64(digest(key, salt, SCRYPT))}


def verifier(key, store, now):
    """The content of a new verifier file for `key`: no field holds the key."""
    return {'version': 1, 'user': USER, 'algorithm': 'scrypt', **hashed(key), 'store': store, 'createdAt': now,
            'generation': secrets.token_hex(8)}


HASH_FIELDS = ('params', 'salt', 'hash', 'store')


def with_pending(data, key, store, keep='active'):
    """The verifier `data` with the entry `pending` for the new key `key` of the store item `store`. `keep` names the
    entry of `data` that stays as the active hash: 'active', or 'pending' (the stored key of an unfinished rotate).
    The other entry goes, so the verifier has two hashes at most. The generation stays, so the sessions live on."""
    base = {name: value for name, value in data.items() if name != 'pending'}
    if keep == 'pending':
        base.update({name: data['pending'][name] for name in HASH_FIELDS})
    return {**base, 'pending': {**hashed(key), 'store': store}}


def fitting_entry(data, key):
    """The entry of the verifier `data` whose hash fits `key`: 'pending', 'active', or None."""
    if data.get('pending') and key_fits(data['pending'], key):
        return 'pending'
    return 'active' if key_fits(data, key) else None


def replace_durably(scratch, path):
    """os.replace of the synced file `scratch` onto `path`, then a sync of the folder, so the new file survives a
    power loss once this returns."""
    os.replace(scratch, path)
    folder = os.open(Path(path).parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def valid_hash(entry):
    """True when `entry` has valid scrypt parameters, a salt and a hash in base64."""
    params = entry.get('params')
    try:
        if set(params) != set(SCRYPT) or not all(type(params[k]) is int and params[k] > 0 for k in SCRYPT):
            return False
        base64.b64decode(entry['salt'], validate=True)
        base64.b64decode(entry['hash'], validate=True)
    except (TypeError, KeyError, ValueError):
        return False
    return True


def write_verifier(path, data):
    """Replace the verifier file in one step: a synced scratch file of mode 0600 in the same folder, then
    os.replace and a sync of the folder."""
    write_private(path, data, '.admin-login-')


def write_private(path, data, prefix):
    """Replace the JSON file `path` in one step: a synced scratch file of mode 0600 in the same folder, then
    os.replace and a sync of the folder. A link at `path` is replaced, not followed."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, scratch = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(json.dumps(data, indent=2) + '\n')
            handle.flush()
            os.fsync(handle.fileno())
        replace_durably(scratch, path)
    except BaseException:
        try:
            os.unlink(scratch)
        except OSError:
            pass
        raise


def read_verifier(path):
    """The verifier as a dict, or None when the file is absent or not a valid verifier."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('algorithm') != 'scrypt' or data.get('user') != USER:
        return None
    if not valid_hash(data) or not isinstance(data.get('generation'), str) or not isinstance(data.get('store'), dict):
        return None
    # A `pending` entry that is not valid counts as absent: the active key still works.
    pending = data.get('pending')
    if pending is not None and not (isinstance(pending, dict) and valid_hash(pending)
                                    and isinstance(pending.get('store'), dict)):
        data.pop('pending')
    return data


def session_key(sid):
    """The key of a session id in the session table and the session file: its SHA-256 in hex."""
    return hashlib.sha256(sid.encode('utf-8', 'replace')).hexdigest()


def a_time(value):
    return type(value) in (int, float) and math.isfinite(value)


def read_sessions(path):
    """The rows (key, generation, last use, last cookie) of the session file, times in seconds of the wall clock:
    [] when the file is missing, None when it is not valid. Not valid: a link, not a regular file, not of the user of
    this process, a mode other than 0600, more than SESSIONS_BYTES, or content that is not the form of save()."""
    try:
        # O_NONBLOCK: a FIFO at the path must not stop the start; fstat then refuses it.
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
                     | getattr(os, 'O_NONBLOCK', 0))
    except FileNotFoundError:
        return []
    except OSError:  # a link (ELOOP) or a file that cannot be read
        return None
    with os.fdopen(fd, 'rb') as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size > SESSIONS_BYTES):
            return None
        raw = handle.read(SESSIONS_BYTES + 1)
    try:
        data = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return None
    # type() is int: the JSON true is a bool, and True == 1 in Python.
    rows = (data.get('sessions') if isinstance(data, dict) and type(data.get('version')) is int
            and data['version'] == 1 else None)
    if not isinstance(rows, list) or len(raw) > SESSIONS_BYTES:
        return None
    if not all(isinstance(row, dict) and set(row) == SESSION_FIELDS and isinstance(row['sha256'], str)
               and re.fullmatch(r'[0-9a-f]{64}', row['sha256']) and isinstance(row['generation'], str)
               and a_time(row['lastUse']) and a_time(row['lastCookie']) for row in rows):
        return None
    return [(row['sha256'], row['generation'], row['lastUse'], row['lastCookie']) for row in rows]


def key_fits(entry, key):
    try:
        given = digest(key, base64.b64decode(entry['salt']), entry['params'])
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(given, base64.b64decode(entry['hash']))


def matches(data, user, key):
    """True when `user` and `key` fit the verifier `data`: its active key or its `pending` key. The comparisons run
    in constant time."""
    good_user = hmac.compare_digest(user.encode('utf-8', 'replace'), data['user'].encode('utf-8'))
    good_key = key_fits(data, key)
    if data.get('pending'):
        good_key = key_fits(data['pending'], key) or good_key
    return good_key and good_user


class Logins:
    """The login state of one server: the verifier of the file, the sessions and the throttle. With `sessions_path`,
    the sessions survive a restart in that file (read_sessions, save)."""

    def __init__(self, path, clock=time.monotonic, sessions_path=None, wall=time.time, log=None):
        self.path = Path(path)
        # `clock` measures the session times and the throttle; `wall` gives the times of the session file, which must
        # mean the same moment after a restart.
        self.clock = clock
        self.wall = wall
        self.log = log or (lambda message: None)
        self.lock = threading.Lock()
        # One login try at a time: the check of the lock time, the key check and the count of the failures.
        self.gate = threading.Lock()
        # One write of the session file at a time; each write takes the table after it holds this lock.
        self.saving = threading.Lock()
        self.stamp = None
        self.data = None
        # session_key(session id) -> [generation, last use, last time the cookie went out, server-minted session id].
        # A session of the session file has None as its id until its first request after the start.
        self.sessions = {}
        self.sessions_path = Path(sessions_path) if sessions_path else None
        self.failures = 0
        self.locked_until = 0.0
        if self.sessions_path:
            self.sessions = self.load()
            # The first read of the verifier drops each session of another generation and writes the file again.
            self.current()

    def load(self):
        """The sessions of the session file that are younger than SESSION_SECONDS. A time in the future counts as
        now."""
        rows = read_sessions(self.sessions_path)
        if rows is None:
            self.log(f'login: the session file {self.sessions_path} is not valid (a link, not mode 0600, not of this '
                     'user, or not its form); no session kept from it')
            return {}
        now, wall = self.clock(), self.wall()
        sessions = {}
        for key, generation, used, cookie in rows:
            used, cookie = now - max(0.0, wall - used), now - max(0.0, wall - cookie)
            if now - used <= SESSION_SECONDS:
                sessions[key] = [generation, used, cookie, None]
        return sessions

    def save(self):
        """Write the session file: the SHA-256 of each session id, never the id, with its generation and times. A
        failed write keeps the sessions of this run and gives one log line."""
        if self.sessions_path is None:
            return
        with self.saving:
            with self.lock:
                offset = self.wall() - self.clock()
                rows = [{'sha256': key, 'generation': entry[0], 'lastUse': round(entry[1] + offset, 3),
                         'lastCookie': round(entry[2] + offset, 3)} for key, entry in self.sessions.items()]
            try:
                write_private(self.sessions_path, {'version': 1, 'sessions': rows}, '.sessions-')
            except OSError as error:
                self.log(f'login: cannot write the session file {self.sessions_path}: {type(error).__name__}')

    def current(self):
        """The verifier of the file now, or None. A new generation ends each session."""
        try:
            info = os.stat(self.path)
            stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        with self.lock:
            dropped = False
            if stamp != self.stamp:
                self.stamp = stamp
                self.data = read_verifier(self.path) if stamp else None
                generation = self.data['generation'] if self.data else None
                kept = {key: entry for key, entry in self.sessions.items() if entry[0] == generation}
                dropped = len(kept) != len(self.sessions)
                self.sessions = kept
            data = self.data
        if dropped:
            self.save()
        return data

    def generation(self):
        data = self.current()
        return data['generation'] if data else None

    def session(self, sid):
        """(True, stored session id to send again or None) for a live session id, else (False, None). A hit renews the
        session, and a renewed cookie uses the server-minted id from the table rather than the request header. A
        session of the session file has no id in the table: its first request stores the id, whose SHA-256 fits, and
        the cookie goes out again at a later request."""
        generation = self.generation()
        if not sid or generation is None:
            return False, None
        key = session_key(sid)
        now = self.clock()
        with self.lock:
            entry = self.sessions.get(key)
            if entry is None or entry[0] != generation or now - entry[1] > SESSION_SECONDS:
                self.sessions.pop(key, None)
                return False, None
            minted = entry[3]
            if minted is None:
                entry[3] = sid
            entry[1] = now
            again = minted is not None and now - entry[2] >= COOKIE_SECONDS
            if again:
                entry[2] = now
        if again:
            self.save()
        return True, (minted if again else None)

    def alive(self, sid):
        """True while session() would take the session id, but with no renewal: an open chat socket asks at each ping,
        and it must not keep its session alive by itself. A logout, a new key and the end of the session end it."""
        generation = self.generation()
        if not sid or generation is None:
            return False
        with self.lock:
            entry = self.sessions.get(session_key(sid))
            return entry is not None and entry[0] == generation and self.clock() - entry[1] <= SESSION_SECONDS

    def retry_after(self):
        """The seconds until the next login try is taken, or 0."""
        with self.lock:
            left = self.locked_until - self.clock()
            return int(left) + 1 if left > 0 else 0

    def login(self, user, key):
        """(session id, 0) for the right user name and key, (None, 0) for a wrong one, (None, seconds) while the
        throttle refuses each try. One try at a time: the lock time is checked, the key is checked and the failures
        are counted in one locked step, so parallel tries cannot pass the fifth failure."""
        with self.gate:
            wait = self.retry_after()
            if wait:
                return None, wait
            data = self.current()
            if data is None:
                return None, 0
            if matches(data, user, key):
                now = self.clock()
                sid = secrets.token_urlsafe(32)
                with self.lock:
                    self.failures = 0
                    self.sessions = {s: e for s, e in self.sessions.items() if now - e[1] <= SESSION_SECONDS}
                    self.sessions[session_key(sid)] = [data['generation'], now, now, sid]
                self.save()
                return sid, 0
            with self.lock:
                self.failures += 1
                if self.failures >= FAILURES:
                    self.failures = 0
                    self.locked_until = self.clock() + LOCK_SECONDS
            return None, 0

    def logout(self, sid):
        with self.lock:
            gone = self.sessions.pop(session_key(sid), None)
        if gone is not None:
            self.save()

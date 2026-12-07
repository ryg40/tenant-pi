"""Web Push for the Chatr phone PWA: VAPID P-256 key handling, subscription storage, and delivery via push_sender.mjs.

The VAPID private key comes only from the environment variable `SERVR_VAPID_PRIVATE_KEY` (base64url of the raw 32-byte
P-256 private scalar). servr derives the public key once at startup via Node's `crypto` (passing the private key on
stdin with a bounded timeout) and caches it; no key file is written in the repository or in servr's data directory.
Without a valid key or without `node` on the server PATH, push stays off.

Subscriptions live in `<state_dir>/push-subscriptions.json` with mode 0600, capped at MAX_SUBSCRIPTIONS (4). Production
accepts only subscription endpoints whose origin is `https://fcm.googleapis.com` (default port 443, no userinfo, no
redirects), checked at subscribe time and again before each send; tests patch `_TEST_ALLOWED_ENDPOINT_ORIGINS` for
local fakes. A 404 or 410 response from the push service drops that subscription. Each push payload carries only
`title` (`chatPwaName`), `body` (`<pane name>: <kind>`, where `<kind>` is `question`, `permission`, `auth`,
`waiting` or `owner row`) and an optional `tag` (`pane:` plus 16 hex digits of the SHA-256 of the pane address, for
one notification per pane address): no agent text, no question text, no path and no raw address. Python 3 standard library only; P-256
derivation, encryption and HTTPS delivery run in the Node child `push_sender.mjs`.
"""
import base64
import contextlib
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import secrets
import select
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

import artifactr_store as store_lib

VAPID_KEY_ENV = 'SERVR_VAPID_PRIVATE_KEY'
KEY_PATH = '/chat/push/key'
SUBSCRIBE_PATH = '/chat/push/subscribe'
UNSUBSCRIBE_PATH = '/chat/push/unsubscribe'
HELD_PATH = '/chat/push/held'
BLOCKED_KINDS = ('question', 'permission', 'auth')
PUSH_KINDS = ('question', 'permission', 'auth', 'waiting', 'owner row')
MAX_SUBSCRIPTIONS = 4
SUBSCRIPTIONS_FILE = 'push-subscriptions.json'
SUBSCRIPTIONS_LIMIT = 64 * 1024
BODY_LIMIT = 4096
ENDPOINT_LIMIT = 2048
DEFAULT_TTL = 300
MAX_TTL = 2419200
SEND_TIMEOUT_SECONDS = 10
DERIVE_TIMEOUT_SECONDS = 5
SENDER_STDOUT_LIMIT = 16 * 1024
SENDER_SCRIPT = Path(__file__).resolve().with_name('push_sender.mjs')
ALLOWED_ENDPOINT_ORIGIN = 'https://fcm.googleapis.com'
# Test-only seam: tests patch this module attribute with exact local fake `https://127.0.0.1:<port>` origins.
# Never populated from config files or environment variables.
_TEST_ALLOWED_ENDPOINT_ORIGINS = ()
# Allowlisted environment variables passed to `node push_sender.mjs`. Never includes SERVR_VAPID_PRIVATE_KEY
# (which travels only on the private stdin pipe) or login/bridge tokens.
SENDER_ENV_NAMES = (
    'PATH', 'HOME', 'TMPDIR',
    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS',
    'HTTPS_PROXY', 'https_proxy', 'NO_PROXY', 'no_proxy',
)
NOFOLLOW = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
BASE64URL_RE = re.compile(r'[A-Za-z0-9_-]+={0,2}')

# NIST P-256 (prime256v1 / secp256r1) curve parameters for public-point validation and scalar range checks.
P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
P256_A = P256_P - 3
P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def _b64u_encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _b64u_decode(value, expected_len):
    if not isinstance(value, str) or not value.isascii() or not BASE64URL_RE.fullmatch(value):
        return None
    stripped = value.rstrip('=')
    pad = '=' * ((4 - len(stripped) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(stripped + pad)
    except ValueError:
        return None
    if len(raw) != expected_len or _b64u_encode(raw) != stripped:
        return None
    return raw


def p256_on_curve(x, y):
    return 0 <= x < P256_P and 0 <= y < P256_P and (y * y - (x * x * x + P256_A * x + P256_B)) % P256_P == 0


def validate_vapid_private_scalar(value):
    """Validate `value` as a base64url 32-byte P-256 private scalar (1 <= d < n) and return canonical base64url."""
    if not isinstance(value, str):
        return None
    raw = _b64u_decode(value.strip(), 32)
    if raw is None:
        return None
    scalar = int.from_bytes(raw, 'big')
    if not (1 <= scalar < P256_N):
        return None
    return _b64u_encode(raw)


def leader_exited(child):
    """Return True if `child` has exited, observing without reaping via `waitid(..., WNOWAIT)` or a kqueue filter."""
    # Feature check, not a platform name: Python on macOS and the BSDs has no os.waitid.
    if not hasattr(os, 'waitid'):
        return _leader_exited_kqueue(child)
    try:
        return os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
    except ChildProcessError:
        return True


def _leader_exited_kqueue(child):
    """Return True if `child` has exited, using a one-shot kqueue `NOTE_EXIT` probe that never reaps."""
    if child.returncode is not None:
        return True
    kq = select.kqueue()
    try:
        event = select.kevent(
            child.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXIT)
        try:
            kq.control([event], 0, 0)
        except ProcessLookupError:
            # macOS refuses to attach to a zombie with ESRCH. The pid is our own child and nothing reaps it before
            # CancelScope.retire(), so the zombie keeps the pid and no other process can hold it: ESRCH means exited.
            return True
        # FreeBSD attaches to a zombie and fires at once; an exit after the attach fires too.
        return any(fired.fflags & select.KQ_NOTE_EXIT for fired in kq.control(None, 1, 0))
    finally:
        kq.close()


def wait_leader_unreaped(child, pidfd, timeout):
    """Wait up to `timeout` seconds for `child` to exit without reaping it."""
    if timeout <= 0 or leader_exited(child):
        return
    if pidfd is not None:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(pidfd, selectors.EVENT_READ)
                selector.select(timeout)
            return
        except (OSError, ValueError):
            pass
    end = time.monotonic() + timeout
    while not leader_exited(child):
        rem = end - time.monotonic()
        if rem <= 0:
            return
        time.sleep(min(rem, 0.02))


def _accepts_kwarg(func, name):
    target = getattr(func, 'side_effect', None)
    if callable(target):
        func = target
    try:
        params = inspect.signature(func).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        param.kind is inspect.Parameter.VAR_KEYWORD
        or (param.name == name and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ))
        for param in params
    )


class CancelScope:
    """Thread-safe cancellation flag and serialized process-group kill/retire for one active child.

    The stored process group ID is cleared under the lock before the caller reaps the leader, so neither `cancel()`
    nor `retire()` can ever signal a process group ID after its leader has been reaped.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = False
        self._child = None
        self._pgid = None

    def is_cancelled(self):
        with self._lock:
            return self._cancelled

    def register(self, child):
        with self._lock:
            if self._cancelled:
                with contextlib.suppress(ProcessLookupError, OSError):
                    os.killpg(child.pid, signal.SIGKILL)
                return False
            self._child = child
            self._pgid = child.pid
            return True

    def cancel(self):
        with self._lock:
            self._cancelled = True
            if self._pgid is not None:
                with contextlib.suppress(ProcessLookupError, OSError):
                    os.killpg(self._pgid, signal.SIGKILL)

    def retire(self, child, *, kill_group=False):
        with self._lock:
            if self._child is child:
                if kill_group and self._pgid is not None:
                    with contextlib.suppress(ProcessLookupError, OSError):
                        os.killpg(self._pgid, signal.SIGKILL)
                self._child = None
                self._pgid = None


def _run_node_command(node_path, flag, stdin_obj, env, timeout_seconds, cancel=None):
    """Run `node push_sender.mjs <flag>` with optional JSON stdin and parse one JSON object from stdout."""
    scope = cancel if cancel is not None else CancelScope()
    if scope.is_cancelled():
        return {'ok': False, 'status': None, 'error': 'cancelled'}
    payload_bytes = None if stdin_obj is None else (json.dumps(stdin_obj, separators=(',', ':')) + '\n').encode('utf-8')
    try:
        child = subprocess.Popen(
            [node_path, str(SENDER_SCRIPT), flag],
            env=env,
            bufsize=0,
            stdin=subprocess.PIPE if payload_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as error:
        return {'ok': False, 'status': None, 'error': type(error).__name__}
    if not scope.register(child):
        if child.stdin is not None:
            with contextlib.suppress(OSError):
                child.stdin.close()
        with contextlib.suppress(OSError):
            child.stdout.close()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            child.wait(timeout=2)
        return {'ok': False, 'status': None, 'error': 'cancelled'}

    stdin = child.stdin
    stdout = child.stdout
    pidfd = None
    if hasattr(os, 'pidfd_open'):
        with contextlib.suppress(OSError):
            pidfd = os.pidfd_open(child.pid)
    data = bytearray()
    write_view = memoryview(payload_bytes) if payload_bytes is not None else None
    end = time.monotonic() + timeout_seconds
    kill_group = True
    err = None
    try:
        if stdin is not None:
            os.set_blocking(stdin.fileno(), False)
        with selectors.DefaultSelector() as selector:
            if stdin is not None:
                selector.register(stdin, selectors.EVENT_WRITE, 'stdin')
            selector.register(stdout, selectors.EVENT_READ, 'stdout')
            pidfd_registered = False
            while True:
                if scope.is_cancelled():
                    err = 'cancelled'
                    break
                wait = min(end - time.monotonic(), 0.25)
                if wait <= 0:
                    err = 'timeout'
                    break
                if stdin is not None and not write_view:
                    with contextlib.suppress(KeyError, ValueError):
                        selector.unregister(stdin)
                    stdin.close()
                    stdin = None
                exited = leader_exited(child)
                if stdout.closed and exited:
                    kill_group = False
                    break
                if stdout.closed and pidfd is not None and not pidfd_registered:
                    try:
                        selector.register(pidfd, selectors.EVENT_READ, 'pidfd')
                        pidfd_registered = True
                    except (OSError, ValueError):
                        with contextlib.suppress(OSError):
                            os.close(pidfd)
                        pidfd = None
                if not selector.get_map():
                    wait_leader_unreaped(child, None, wait)
                    continue
                ready = selector.select(wait)
                ready_names = {key.data for key, _ in ready}
                if stdin is not None and 'stdin' in ready_names:
                    try:
                        written = os.write(stdin.fileno(), write_view)
                        write_view = write_view[written:]
                        if not write_view:
                            selector.unregister(stdin)
                            stdin.close()
                            stdin = None
                    except BlockingIOError:
                        pass
                    except OSError:
                        with contextlib.suppress(KeyError, ValueError):
                            selector.unregister(stdin)
                        with contextlib.suppress(OSError):
                            stdin.close()
                        stdin = None
                if not stdout.closed and 'stdout' in ready_names:
                    chunk = os.read(stdout.fileno(), SENDER_STDOUT_LIMIT + 1)
                    if not chunk:
                        selector.unregister(stdout)
                        stdout.close()
                    else:
                        data += chunk
                        if len(data) > SENDER_STDOUT_LIMIT:
                            err = 'sender_output_too_large'
                            break
                elif not ready_names and not stdout.closed and exited:
                    selector.unregister(stdout)
                    stdout.close()
                    break
    except OSError as error:
        err = type(error).__name__
    finally:
        if pidfd is not None:
            with contextlib.suppress(OSError):
                os.close(pidfd)
        if stdin is not None:
            with contextlib.suppress(OSError):
                stdin.close()
        with contextlib.suppress(OSError):
            stdout.close()
        scope.retire(child, kill_group=kill_group)
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            child.wait(timeout=2)

    if err is not None:
        return {'ok': False, 'status': None, 'error': err}
    if len(data) > SENDER_STDOUT_LIMIT:
        return {'ok': False, 'status': None, 'error': 'sender_output_too_large'}
    try:
        result = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        return {'ok': False, 'status': None, 'error': 'sender_invalid_output'}
    if not isinstance(result, dict):
        return {'ok': False, 'status': None, 'error': 'sender_invalid_output'}
    return result


def generate_vapid_private_key(*, node_path=None, env=None, timeout_seconds=DERIVE_TIMEOUT_SECONDS):
    """Return a fresh P-256 private scalar as unpadded base64url (32 bytes -> 43 chars). Writes no file."""
    node = node_path if node_path is not None else node_program(env)
    if node is not None and SENDER_SCRIPT.is_file():
        result = _run_node_command(node, '--keygen', None, sender_env(env), timeout_seconds)
        if result.get('ok'):
            clean = validate_vapid_private_scalar(result.get('privateKey'))
            if clean is not None:
                return clean
    scalar = secrets.randbelow(P256_N - 1) + 1
    return _b64u_encode(scalar.to_bytes(32, 'big'))


def derive_vapid_public_key(private_key, *, node_path=None, env=None, timeout_seconds=DERIVE_TIMEOUT_SECONDS):
    """Derive the uncompressed P-256 public key with Node's `crypto` (private key on stdin, bounded time)."""
    clean_priv = validate_vapid_private_scalar(private_key)
    if clean_priv is None:
        return None
    node = node_path if node_path is not None else node_program(env)
    if node is None or not SENDER_SCRIPT.is_file():
        return None
    result = _run_node_command(node, '--derive-public', {'privateKey': clean_priv}, sender_env(env), timeout_seconds)
    if not result.get('ok'):
        return None
    return validate_p256dh(result.get('publicKey'))


def parse_vapid_private_key(value, *, node_path=None, env=None, timeout_seconds=DERIVE_TIMEOUT_SECONDS):
    """Validate `value` as a base64url 32-byte P-256 private scalar and return `(private_b64u, public_b64u)` or None."""
    clean_priv = validate_vapid_private_scalar(value)
    if clean_priv is None:
        return None
    pub = derive_vapid_public_key(clean_priv, node_path=node_path, env=env, timeout_seconds=timeout_seconds)
    if pub is None:
        return None
    return clean_priv, pub


def _endpoint_origin(value):
    """Parse an ASCII https:// endpoint without userinfo or control chars and return its canonical origin or None."""
    if not isinstance(value, str) or not value or not value.isascii() or len(value) > ENDPOINT_LIMIT:
        return None
    if re.search(r'[\x00-\x20\x7f]', value):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme.lower() != 'https' or not parts.hostname
            or parts.username is not None or parts.password is not None or '@' in parts.netloc):
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    host = parts.hostname.lower()
    host_netloc = f'[{host}]' if ':' in host else host
    expected_netloc = f'{host_netloc}:{port}' if port is not None else host_netloc
    if parts.netloc.lower() != expected_netloc:
        return None
    if port in (None, 443):
        return f'https://{host_netloc}'
    return f'https://{host_netloc}:{port}'


def _test_origin_for_endpoint(value):
    origin = _endpoint_origin(value)
    if origin is None or origin == ALLOWED_ENDPOINT_ORIGIN:
        return None
    if origin in _TEST_ALLOWED_ENDPOINT_ORIGINS:
        return origin
    return None


def validate_endpoint(value):
    """Validate a Web Push subscription endpoint against the allowed origin (`https://fcm.googleapis.com` default port)."""
    origin = _endpoint_origin(value)
    if origin is None:
        return None
    if origin == ALLOWED_ENDPOINT_ORIGIN or origin in _TEST_ALLOWED_ENDPOINT_ORIGINS:
        return value
    return None


def validate_p256dh(value):
    """Validate a subscription p256dh key: base64url 65-byte uncompressed P-256 point on the curve."""
    raw = _b64u_decode(value.strip(), 65) if isinstance(value, str) else None
    if raw is None or raw[0] != 0x04:
        return None
    x = int.from_bytes(raw[1:33], 'big')
    y = int.from_bytes(raw[33:65], 'big')
    if not p256_on_curve(x, y):
        return None
    return _b64u_encode(raw)


def validate_auth(value):
    """Validate a subscription auth secret: base64url 16-byte value."""
    raw = _b64u_decode(value.strip(), 16) if isinstance(value, str) else None
    return _b64u_encode(raw) if raw is not None else None


def _parse_subscription_entry(obj, *, check_endpoint=True):
    if not isinstance(obj, dict):
        return None
    raw_endpoint = obj.get('endpoint')
    if check_endpoint:
        endpoint = validate_endpoint(raw_endpoint)
    else:
        endpoint = raw_endpoint if (isinstance(raw_endpoint, str) and raw_endpoint and len(raw_endpoint) <= ENDPOINT_LIMIT) else None
    keys = obj.get('keys')
    if endpoint is None or not isinstance(keys, dict):
        return None
    p256dh = validate_p256dh(keys.get('p256dh'))
    auth = validate_auth(keys.get('auth'))
    if p256dh is None or auth is None:
        return None
    return {'endpoint': endpoint, 'keys': {'p256dh': p256dh, 'auth': auth}}


def parse_subscription_payload(obj):
    """Validate a subscribe JSON object and return `{'endpoint': ..., 'keys': {'p256dh': ..., 'auth': ...}}` or None."""
    return _parse_subscription_entry(obj, check_endpoint=True)


def node_program(env=None):
    """The path of `node` on PATH, or None. Checked dynamically so installing or removing Node takes effect."""
    source = os.environ if env is None else env
    return shutil.which('node', path=source.get('PATH', ''))


def sender_env(env=None):
    """Allowlisted environment for `node push_sender.mjs` (never includes SERVR_VAPID_PRIVATE_KEY)."""
    source = os.environ if env is None else env
    return {name: value for name, value in source.items() if name in SENDER_ENV_NAMES}


def _default_pwa_name():
    try:
        return store_lib.chat_pwa_of(store_lib.load_config())['name']
    except store_lib.ConfigError:
        return store_lib.CHAT_PWA_DEFAULTS['name']


def _default_tailnet_host():
    try:
        pair = store_lib.tailnet_of(store_lib.load_config())
    except store_lib.ConfigError:
        return None
    return pair[0] if pair else None


def pane_tag(pane_key):
    """Return `pane:` plus the first 16 hex digits of the SHA-256 of the pane address, or None without an address."""
    if not isinstance(pane_key, str) or not pane_key:
        return None
    return 'pane:' + hashlib.sha256(pane_key.encode('utf-8', 'surrogatepass')).hexdigest()[:16]


def build_payload(kind, pane_name, title=None, pane_key=None):
    """Build the minimal Web Push payload: `{title: '<chatPwaName>', body: '<pane>: <kind>'}` plus an optional `tag`.

    `kind` must be in `PUSH_KINDS` (`question`, `permission`, `auth`, `waiting` or `owner row`). No agent text, no
    question text and no path enter the payload. With a pane address (`pane_key`), `tag` is `pane_tag(pane_key)`: the
    same for each kind of one address, so a new push replaces the old notification of that pane. Without one, no tag.
    """
    if kind not in PUSH_KINDS:
        raise ValueError(f'kind must be one of {PUSH_KINDS}')
    clean_pane = store_lib.clean_title(pane_name, limit=80) if isinstance(pane_name, str) else ''
    if not clean_pane:
        clean_pane = 'pane'
    if title is None:
        resolved_title = _default_pwa_name()
    else:
        resolved_title = store_lib.clean_title(title, limit=60) or store_lib.CHAT_PWA_DEFAULTS['name']
    payload = {'title': resolved_title, 'body': f'{clean_pane}: {kind}'}
    tag = pane_tag(pane_key)
    if tag is not None:
        payload['tag'] = tag
    return payload


def _run_sender(node_path, job, env, timeout_seconds=SEND_TIMEOUT_SECONDS, cancel=None):
    """Run `node push_sender.mjs` with one JSON job on stdin and parse one JSON result from stdout."""
    result = _run_node_command(node_path, '--stdin', job, env, timeout_seconds, cancel=cancel)
    status = result.get('status')
    if status is not None and type(status) is not int:
        status = None
    return {
        'ok': bool(result.get('ok')),
        'status': status,
        'error': result.get('error') if isinstance(result.get('error'), str) else None,
    }


class PushService:
    """Manages VAPID key readiness, private subscription storage (mode 0600, max 4), and push delivery."""

    def __init__(self, state_dir=None, log=None, env=None, pwa_reader=None, tailnet_reader=None,
                 timeout_seconds=SEND_TIMEOUT_SECONDS, on_change=None):
        self._state_dir = Path(state_dir) if state_dir is not None else None
        self._log = log or (lambda _msg: None)
        self._env = env
        self._pwa_reader = pwa_reader
        self._tailnet_reader = tailnet_reader
        self._timeout_seconds = timeout_seconds
        self._on_change = on_change
        self._lock = threading.Lock()
        self._vapid_resolved = False
        self._vapid_keys = None
        self._vapid_status = None

    def set_on_change(self, callback):
        with self._lock:
            self._on_change = callback

    def _notify_change(self, count):
        with self._lock:
            callback = self._on_change
        if callback is not None:
            callback(count)

    def _current_env(self):
        return os.environ if self._env is None else self._env

    def state_dir(self):
        return self._state_dir if self._state_dir is not None else store_lib.state_dir()

    def subscriptions_path(self):
        return self.state_dir() / SUBSCRIPTIONS_FILE

    def _resolve_vapid_unlocked(self):
        if self._vapid_resolved:
            return self._vapid_keys
        self._vapid_resolved = True
        env = self._current_env()
        raw = env.get(VAPID_KEY_ENV)
        if not raw:
            self._vapid_status = 'absent'
            return None
        clean_priv = validate_vapid_private_scalar(raw)
        if clean_priv is None:
            self._vapid_status = 'invalid'
            return None
        node = node_program(env)
        if node is None:
            self._vapid_status = 'no_node'
            return None
        if not SENDER_SCRIPT.is_file():
            self._vapid_status = 'derive_failed'
            return None
        pub = derive_vapid_public_key(
            clean_priv,
            node_path=node,
            env=env,
            timeout_seconds=min(self._timeout_seconds, DERIVE_TIMEOUT_SECONDS),
        )
        if pub is None:
            self._vapid_status = 'derive_failed'
            return None
        self._vapid_keys = (clean_priv, pub)
        self._vapid_status = 'ok'
        return self._vapid_keys

    def vapid_keys(self):
        with self._lock:
            return self._resolve_vapid_unlocked()

    def startup_log(self):
        with self._lock:
            self._resolve_vapid_unlocked()
            status = self._vapid_status
        if status == 'absent':
            return
        if status == 'invalid':
            self._log(f'push: off ({VAPID_KEY_ENV} is not a valid base64url 32-byte P-256 private key)')
        elif status == 'no_node':
            self._log('push: off (node is not on PATH)')
        elif status == 'derive_failed':
            self._log('push: off (could not derive VAPID public key with node)')
        elif status == 'ok':
            self._log('push: on')

    def enabled(self):
        return (self.vapid_keys() is not None
                and node_program(self._current_env()) is not None
                and SENDER_SCRIPT.is_file())

    def public_key(self):
        keys = self.vapid_keys()
        if keys is None or node_program(self._current_env()) is None or not SENDER_SCRIPT.is_file():
            return None
        return keys[1]

    def status_payload(self):
        pub = self.public_key()
        if pub is None:
            return {'enabled': False, 'publicKey': None}
        return {'enabled': True, 'publicKey': pub}

    def subject(self):
        if self._tailnet_reader is not None:
            pair = self._tailnet_reader()
            host = pair[0] if pair else None
        else:
            host = _default_tailnet_host()
        return f'https://{host}' if host else 'https://localhost'

    def _pwa_name(self):
        if self._pwa_reader is not None:
            pwa = self._pwa_reader()
            if isinstance(pwa, dict) and isinstance(pwa.get('name'), str) and pwa['name']:
                return pwa['name']
        return _default_pwa_name()

    def _read_subscriptions_unlocked(self, *, filter_endpoints=True):
        path = self.subscriptions_path()
        try:
            fd = os.open(path, NOFOLLOW)
        except FileNotFoundError:
            return []
        except OSError:
            self._log('push: subscriptions file cannot be opened safely')
            return []
        try:
            with os.fdopen(fd, 'rb') as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode):
                    return []
                raw = handle.read(SUBSCRIPTIONS_LIMIT + 1)
        except OSError:
            return []
        if len(raw) > SUBSCRIPTIONS_LIMIT:
            return []
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return []
        if not isinstance(data, dict) or not isinstance(data.get('subscriptions'), list):
            return []
        valid = []
        seen = set()
        for entry in data['subscriptions']:
            parsed = _parse_subscription_entry(entry, check_endpoint=filter_endpoints)
            if parsed is None or parsed['endpoint'] in seen:
                continue
            seen.add(parsed['endpoint'])
            updated_at = entry.get('updatedAt')
            if isinstance(updated_at, str) and updated_at:
                parsed['updatedAt'] = updated_at
            valid.append(parsed)
        return valid[-MAX_SUBSCRIPTIONS:]

    def _write_subscriptions_unlocked(self, items):
        path = self.subscriptions_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        doc = {'v': 1, 'subscriptions': items[-MAX_SUBSCRIPTIONS:]}
        data = (json.dumps(doc, indent=2) + '\n').encode('utf-8')
        fd, scratch = tempfile.mkstemp(dir=path.parent, prefix='.push-subs-')
        try:
            with os.fdopen(fd, 'wb') as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(scratch, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(scratch)
            raise

    def list_subscriptions(self):
        with self._lock:
            return list(self._read_subscriptions_unlocked())

    def has_subscriptions(self):
        with self._lock:
            return bool(self._read_subscriptions_unlocked())

    def subscribe(self, obj):
        """Validate and store a subscription (mode 0600, max 4; newest kept). Raises ValueError on bad input."""
        parsed = parse_subscription_payload(obj)
        if parsed is None:
            raise ValueError('invalid subscription')
        parsed['updatedAt'] = store_lib.iso(store_lib.now_utc())
        with self._lock:
            items = [item for item in self._read_subscriptions_unlocked() if item['endpoint'] != parsed['endpoint']]
            items.append(parsed)
            items = items[-MAX_SUBSCRIPTIONS:]
            self._write_subscriptions_unlocked(items)
            count = len(items)
        self._notify_change(count)
        return count

    def holds(self, obj):
        """True when the store holds the subscription `obj` (the same endpoint and keys). Reads only: the switch of the
        inbox asks it on each load. Raises ValueError on bad input."""
        parsed = parse_subscription_payload(obj)
        if parsed is None:
            raise ValueError('invalid subscription')
        with self._lock:
            items = self._read_subscriptions_unlocked()
        return any(item['endpoint'] == parsed['endpoint'] and item['keys'] == parsed['keys'] for item in items)

    def unsubscribe(self, endpoint):
        """Remove one subscription by endpoint. Returns `(removed, count)`. Does not create a missing file."""
        if not isinstance(endpoint, str) or not endpoint or len(endpoint) > ENDPOINT_LIMIT:
            raise ValueError('invalid endpoint')
        with self._lock:
            if not self.subscriptions_path().exists():
                removed, count = False, 0
            else:
                items = self._read_subscriptions_unlocked()
                kept = [item for item in items if item['endpoint'] != endpoint]
                removed = len(kept) != len(items)
                if removed:
                    self._write_subscriptions_unlocked(kept)
                count = len(kept)
        if removed or count == 0:
            self._notify_change(count)
        return removed, count

    def _drop_endpoints(self, endpoints):
        if not endpoints:
            return 0
        with self._lock:
            items = self._read_subscriptions_unlocked()
            kept = [item for item in items if item['endpoint'] not in endpoints]
            dropped = len(items) - len(kept)
            if dropped:
                self._write_subscriptions_unlocked(kept)
            remaining = len(kept)
        if dropped:
            self._notify_change(remaining)
        return dropped

    def send_push(self, kind, pane_name, ttl=DEFAULT_TTL, subject=None, title=None, cancel=None, pane_key=None):
        """Deliver one minimal Web Push notification (`PUSH_KINDS`) to all stored subscriptions."""
        if type(ttl) is not int or not (0 <= ttl <= MAX_TTL):
            raise ValueError('ttl must be an integer from 0 to 2419200')
        resolved_title = self._pwa_name() if title is None else title
        payload = build_payload(kind, pane_name, title=resolved_title, pane_key=pane_key)
        if cancel is not None and cancel.is_cancelled():
            return {'sent': 0, 'dropped': 0, 'failed': 0, 'disabled': False, 'reason': 'cancelled', 'payload': payload, 'results': []}
        env = self._current_env()
        keys = self.vapid_keys()
        node = node_program(env)
        if keys is None or node is None or not SENDER_SCRIPT.is_file():
            return {'sent': 0, 'dropped': 0, 'failed': 0, 'disabled': True, 'reason': 'push off', 'payload': payload, 'results': []}

        with self._lock:
            subs = list(self._read_subscriptions_unlocked(filter_endpoints=False))
        if not subs:
            return {'sent': 0, 'dropped': 0, 'failed': 0, 'disabled': False, 'reason': 'no subscription', 'payload': payload, 'results': []}

        vapid_subject = subject if subject is not None else self.subject()
        payload_text = json.dumps(payload, separators=(',', ':'))
        child_env = sender_env(env)
        timeout_ms = max(100, int(min(self._timeout_seconds, 30) * 1000) - 500)
        sent = failed = 0
        expired = set()
        results = []
        cancelled = False

        for sub in subs:
            if cancel is not None and cancel.is_cancelled():
                cancelled = True
                break
            if validate_endpoint(sub['endpoint']) is None:
                failed += 1
                self._log('push: refused subscription endpoint outside allowed origin')
                results.append({'ok': False, 'status': None, 'dropped': False, 'error': 'endpoint_not_allowed'})
                continue
            job = {
                'endpoint': sub['endpoint'],
                'keys': {'p256dh': sub['keys']['p256dh'], 'auth': sub['keys']['auth']},
                'payload': payload_text,
                'ttl': ttl,
                'timeoutMs': timeout_ms,
                'vapid': {'privateKey': keys[0], 'subject': vapid_subject},
            }
            test_origin = _test_origin_for_endpoint(sub['endpoint'])
            if test_origin is not None:
                job['testAllowedOrigin'] = test_origin
            if cancel is not None and _accepts_kwarg(_run_sender, 'cancel'):
                outcome = _run_sender(node, job, child_env, timeout_seconds=self._timeout_seconds, cancel=cancel)
            else:
                outcome = _run_sender(node, job, child_env, timeout_seconds=self._timeout_seconds)
            if cancel is not None and cancel.is_cancelled() and outcome['error'] == 'cancelled':
                cancelled = True
                break
            status = outcome['status']
            dropped = status in (404, 410)
            if dropped:
                expired.add(sub['endpoint'])
                self._log(f'push: dropped expired subscription (HTTP {status})')
            elif outcome['ok']:
                sent += 1
            else:
                failed += 1
                reason = f'HTTP {status}' if status is not None else (outcome['error'] or 'failed')
                self._log(f'push: delivery failed ({reason})')
            results.append({'ok': outcome['ok'], 'status': status, 'dropped': dropped, 'error': outcome['error']})

        dropped_count = self._drop_endpoints(expired)
        result = {
            'sent': sent,
            'dropped': dropped_count,
            'failed': failed,
            'disabled': False,
            'payload': payload,
            'results': results,
        }
        if cancelled and not results:
            result['reason'] = 'cancelled'
        return result

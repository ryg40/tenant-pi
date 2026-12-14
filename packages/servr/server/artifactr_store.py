"""The artifactr store and the configuration of servr. The CLIs artifactr and servr and the server share this module.

The store is one directory: `<store>/<slug>/` holds the uploaded bytes in `source` and the facts in `meta.json`.
Python 3 standard library only.
"""
import datetime
import errno
import fcntl
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
from urllib.parse import urlsplit

# The service name of servr: the `service` of /healthz, the Server header and the folder of the config and the state.
SERVICE = 'tenant-servr'
# The folder of the artifactr store under the data home.
STORE_FOLDER = 'tenant-artifactr'
DEFAULT_PORT = 6790
SLUG = re.compile(r'[A-Za-z0-9_-]{32}')
SOURCE = 'source'
META = 'meta.json'
MAX_BYTES = 10 * 1024 * 1024
RETENTION_MAX = 3650
# The longest title of an artifact, in characters.
TITLE = 200
# The largest meta.json, in bytes: read_meta reads no larger file, so meta_bytes writes none.
META_LIMIT = 64 * 1024
# content_title reads only the first part of a file, in bytes: a <title>, an <h1>, a front matter block or a first
# heading is near the top. It keeps at most TITLE_TEXT characters of the text of one element (after the characters
# that clean_title removes at the start) or of one heading line.
TITLE_HEAD = 256 * 1024
TITLE_TEXT = 4000
# The origin of a title, the key titleFrom of meta.json: the --title value, the content, or the file name.
GIVEN, CONTENT, FILE = 'given', 'content', 'file'
# The key `remote`: a host name or an SSH alias, with one optional `user@` part. Each part starts with a letter or a
# digit (a user name also with `_`), so no value reads as an option, and no value holds a space or a shell character.
REMOTE = re.compile(r'(?:[A-Za-z0-9_][A-Za-z0-9._-]{0,31}@)?[A-Za-z0-9][A-Za-z0-9._-]{0,252}')
REMOTE_RULE = ('remote is a plain SSH destination: a host name or alias, or user@host, of letters, digits, '
               '".", "_" and "-"; it starts with a letter or a digit; at most 32 characters for the user and 253 '
               'for the host')
# The key `publicOrigin`: the one public origin of the whole server behind a reverse proxy, exactly `https://<name>`
# or `https://<name>:<port>`. The name is a DNS name of letters, digits, "-" and "."; it is no IP address and no
# loopback name; the port is 1 to 65535 with no leading zero and not 443 (write no port for 443, as a browser sends
# none). The old key `walkrPublicOrigin` has the same rule and its old scope: it counts only when `publicOrigin` is
# absent, and then opens only the Walkr page (/walkr and its pass list), as before. The JavaScript copy of this rule is
# PUBLIC_ORIGIN in packages/walkr/src/allowed-hosts.js.
PUBLIC_KEY = 'publicOrigin'
OLD_PUBLIC_KEY = 'walkrPublicOrigin'
LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
PUBLIC_ORIGIN = re.compile(r'https://(?P<name>' + LABEL + r'(?:\.' + LABEL + r')*)(?::(?P<port>[1-9][0-9]{0,4}))?')
PUBLIC_RULE = ('publicOrigin is one origin https://NAME or https://NAME:PORT: a DNS name (no IP address, no '
               'loopback name), no path, no query, no user part; a port from 1 to 65535 and not 443')
# The keys `tailnetServeHost` and `tailnetOwnerLogin`: the host of `tailscale serve` for this server, `NAME` or
# `NAME:PORT` by the name and port rule of publicOrigin, with a name that ends in `.ts.net`; and the Tailscale login of
# the owner, 1 to 320 visible ASCII characters (an RFC 2047 value of a non-ASCII login is ASCII too). Only both keys
# together turn the admission of the serve host on.
TAILNET_HOST_KEY = 'tailnetServeHost'
TAILNET_LOGIN_KEY = 'tailnetOwnerLogin'
TAILNET_RULE = (f'{TAILNET_HOST_KEY} is NAME or NAME:PORT, a name that ends in .ts.net (the port rule of '
                f'publicOrigin), and {TAILNET_LOGIN_KEY} is 1 to 320 visible ASCII characters; set both keys or '
                'neither')
# The key `publicAuthentikUsers`: the user names whose Authentik login of the reverse proxy counts as the login of this
# server for a public request whose client socket is of the user of this server (the SSH forward of the proxy), a list
# of 0 to PUBLIC_USERS_MAX names of 1 to 150 visible ASCII characters each. It needs the key publicOrigin.
PUBLIC_USERS_KEY = 'publicAuthentikUsers'
PUBLIC_USERS_MAX = 16
PUBLIC_USERS_RULE = (f'{PUBLIC_USERS_KEY} is a list of 0 to {PUBLIC_USERS_MAX} user names, each 1 to 150 visible '
                     'ASCII characters')
# The key `ownerRailUpstream`: the loopback WebSocket address of the owner-task producer, `ws://127.0.0.1:<port>/a2ui`
# with port 1 to 65535 and no leading zero. Absent or null turns the owner-rail proxy off.
OWNER_RAIL_KEY = 'ownerRailUpstream'
OWNER_RAIL_UPSTREAM = re.compile(r'ws://127\.0\.0\.1:(?P<port>[1-9][0-9]{0,4})/a2ui')
OWNER_RAIL_RULE = f'{OWNER_RAIL_KEY} is ws://127.0.0.1:PORT/a2ui on loopback, with PORT from 1 to 65535'
# The key `ownerRailHostName`: the name of the host of the owner-task producer, shown as a label on each owner row of
# the inbox. Absent or null shows no label.
OWNER_RAIL_HOST_KEY = 'ownerRailHostName'
OWNER_RAIL_HOST_MAX = 40
OWNER_RAIL_HOST_RULE = (f'{OWNER_RAIL_HOST_KEY} is a string of 1 to {OWNER_RAIL_HOST_MAX} characters with no '
                        'control character')
# The Chatr phone PWA keys: per-host manifest name, theme color, icon tint, and the optional link to another host's
# Chatr PWA. Absent or null values take the safe defaults below.
CHAT_PWA_NAME_KEY = 'chatPwaName'
CHAT_PWA_THEME_KEY = 'chatPwaThemeColor'
CHAT_PWA_TINT_KEY = 'chatPwaIconTint'
CHAT_OTHER_HOST_URL_KEY = 'chatOtherHostUrl'
CHAT_OTHER_HOST_NAME_KEY = 'chatOtherHostName'
CHAT_PWA_DEFAULTS = {
    'name': 'Herdr',
    'theme_color': '#1a1446',
    'icon_tint': '#ffd000',
    'other_host_url': None,
    'other_host_name': None,
}
HEX_COLOR = re.compile(r'#[0-9a-fA-F]{6}')
PWA_PATH = re.compile(r'(?:/[A-Za-z0-9._~-]*)*')
# The key `appPages`: the list of sections served from a built SvelteKit app (for example ["travelr"]). Absent or
# null keeps every section on its classic page. One name on each line, so two tickets that add a name do not change
# the same line. `walkr` switches the Compare page of the Walkr server to its own app (packages/walkr/src/app-files.js
# reads this key); servr itself serves no page for it, so /walkr stays the redirect (OTHER_SERVER_APP_PAGES).
APP_PAGES_KEY = 'appPages'
APP_PAGE_NAMES = frozenset((
    'artifactr',
    'chat',
    'configuratr',
    'travelr',
    'walkr',
))
# The names of APP_PAGE_NAMES that another server reads: servr leaves them out of its app manager and /api/v1/session.
OTHER_SERVER_APP_PAGES = frozenset(('walkr',))
APP_PAGES_RULE = f'{APP_PAGES_KEY} is a list of app section names ({", ".join(sorted(APP_PAGE_NAMES))})'
# The config keys of the old remote and clone design: the CLI keeps them in the file and ignores them.
OLD_KEYS = ('origin', 'tokenFile', 'clone')
# A file of an artifact directory opens with no symlink at the last part of its path.
NOFOLLOW = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)


class ConfigError(Exception):
    """The configuration file cannot be read, or a value in it is not valid."""


def absolute_env(name):
    """An absolute path from the environment, or None: a relative value is ignored, as the XDG rule says."""
    value = os.environ.get(name) or ''
    return Path(value) if os.path.isabs(value) else None


def config_path():
    return (absolute_env('XDG_CONFIG_HOME') or Path.home() / '.config') / SERVICE / 'config.json'


def state_dir():
    return (absolute_env('XDG_STATE_HOME') or Path.home() / '.local/state') / SERVICE


# The Unix socket of the serve host in the state folder (`tailscale serve unix:<path>`), and the longest path in bytes
# that bind and connect take by name: sun_path less its closing zero byte, 108 bytes on Linux and 104 on macOS.
SERVE_SOCKET = 'serve.sock'
SERVE_SOCKET_LIMITS = {True: 107, False: 103}
# Since Tailscale 1.104.4, tailscaled on Linux connects to a Unix target through /proc/self/fd/<n> of the opened
# socket file, with no length limit; older versions and other systems dial the path by name.
TAILSCALE_PINNED_DIAL = '1.104.4'


def serve_socket_path():
    return state_dir() / SERVE_SOCKET


def serve_socket_fit(path):
    """(by_folder, warning) of the serve socket at `path`, for the server and the CLI alike. A path within the limit
    of SERVE_SOCKET_LIMITS: (False, None). On Linux, a longer path: (True, warning); the server binds and checks it
    through /proc/self/fd/<n> of its folder. On another system, a longer path: (False, warning), and the server opens
    no listener. The platform is read at each call."""
    linux = sys.platform.startswith('linux')
    size, limit = len(os.fsencode(str(path))), SERVE_SOCKET_LIMITS[linux]
    if size <= limit:
        return False, None
    if linux:
        return True, (f'{size} bytes, over the {limit}-byte limit of a Unix socket address: servr binds it through '
                      f'its folder, and the phone reaches it only when Tailscale on this computer is '
                      f'{TAILSCALE_PINNED_DIAL} or newer')
    return False, (f'{size} bytes, over the {limit}-byte limit of a Unix socket address on this system: the serve '
                   'socket stays off; set XDG_STATE_HOME to a shorter absolute folder and restart servr')


def store_dir():
    return (absolute_env('XDG_DATA_HOME') or Path.home() / '.local/share') / STORE_FOLDER / 'store'


def app_data_dir():
    """The data folder of servr app builds outside the checkout: `$XDG_DATA_HOME/tenant-servr/app` or
    `~/.local/share/tenant-servr/app`."""
    return (absolute_env('XDG_DATA_HOME') or Path.home() / '.local/share') / SERVICE / 'app'


def load_config():
    """The configuration as a dict; {} when the file is absent."""
    path = config_path()
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ConfigError(f'cannot read {path}: {type(error).__name__}') from None
    if not isinstance(data, dict):
        raise ConfigError(f'{path} does not hold a JSON object')
    return data


def write_config(data):
    """Replace the configuration file in one step, with mode 0600."""
    path = config_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, scratch = tempfile.mkstemp(dir=path.parent, prefix='.config-')
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(json.dumps(data, indent=2) + '\n')
    os.replace(scratch, path)


def port_of(data):
    port = data.get('port', DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ConfigError(f'the port in {config_path()} is not a number from 1 to 65535')
    return port


def remote_of(data):
    """The SSH destination of the key `remote` (a remote store), or None for the store of this computer."""
    value = data.get('remote')
    if value is None:
        return None
    if not valid_remote(value):
        raise ConfigError(f'remote in {config_path()} is not a plain SSH destination')
    return value


def valid_remote(value):
    return isinstance(value, str) and REMOTE.fullmatch(value) is not None


def valid_public_origin(value):
    """The origin of `value` in lower case when it fits PUBLIC_RULE, else None."""
    if not isinstance(value, str) or not value.isascii():
        return None
    value = value.lower()
    match = PUBLIC_ORIGIN.fullmatch(value)
    if match is None:
        return None
    name, port = match.group('name', 'port')
    last = name.rsplit('.', 1)[-1]
    # A last label of digits or of 0x hex makes the name an IPv4 address in a browser (the URL standard).
    if (len(name) > 253 or re.fullmatch(r'[0-9]+|0x[0-9a-f]*', last) or name == 'localhost'
            or name.endswith('.localhost') or port and (int(port) > 65535 or port == '443')):
        return None
    return value


def public_origin_of(data):
    """(origin, site): the origin of the key publicOrigin with site True (the whole server), or of the old key
    walkrPublicOrigin with site False (the Walkr page only) when publicOrigin is absent; (None, False) when both keys
    are absent or null. Raises ConfigError for a value that does not fit PUBLIC_RULE: a bad publicOrigin never falls
    back to the old key."""
    key = PUBLIC_KEY if PUBLIC_KEY in data else OLD_PUBLIC_KEY
    value = data.get(key)
    if value is None:
        return None, False
    origin = valid_public_origin(value)
    if origin is None:
        raise ConfigError(f'{PUBLIC_RULE.replace(PUBLIC_KEY, key, 1)}; the value in {config_path()} is not one')
    return origin, key == PUBLIC_KEY


def tailnet_of(data):
    """(serve host, owner login) of the keys tailnetServeHost and tailnetOwnerLogin, the host in lower case; None when
    both keys are absent or null. Raises ConfigError when only one is set or a value does not fit TAILNET_RULE."""
    host, login = data.get(TAILNET_HOST_KEY), data.get(TAILNET_LOGIN_KEY)
    if host is None and login is None:
        return None
    origin = valid_public_origin('https://' + host) if isinstance(host, str) else None
    host = origin and origin.removeprefix('https://')
    if (not host or not host.partition(':')[0].endswith('.ts.net')
            or not isinstance(login, str) or not re.fullmatch(r'[!-~]{1,320}', login)):
        raise ConfigError(f'{TAILNET_RULE}; the values in {config_path()} are not')
    return host, login


def public_users_of(data):
    """The frozenset of the user names of the key publicAuthentikUsers (it can be empty); None when the key is absent
    or null. Raises ConfigError for any other value."""
    value = data.get(PUBLIC_USERS_KEY)
    if value is None:
        return None
    if (not isinstance(value, list) or len(value) > PUBLIC_USERS_MAX
            or not all(isinstance(name, str) and re.fullmatch(r'[!-~]{1,150}', name) for name in value)):
        raise ConfigError(f'{PUBLIC_USERS_RULE}; the value in {config_path()} is not')
    return frozenset(value)


def tailnet_conflict(data, public):
    """True when tailnetServeHost in `data` names the host of the origin `public`: the origin of public_origin_of that
    the server reads at its start, None when absent or not valid. The server and the CLI use this one rule."""
    if not public:
        return False
    raw = data.get(TAILNET_HOST_KEY)
    return isinstance(raw, str) and raw.strip().lower() == public.removeprefix('https://')


def owner_rail_upstream_of(data):
    """('127.0.0.1', port, '/a2ui') of the key ownerRailUpstream; None when the key is absent or null. Raises
    ConfigError for any other value."""
    value = data.get(OWNER_RAIL_KEY)
    if value is None:
        return None
    if not isinstance(value, str) or not value.isascii():
        raise ConfigError(f'{OWNER_RAIL_RULE}; the value in {config_path()} is not')
    match = OWNER_RAIL_UPSTREAM.fullmatch(value)
    if match is None or int(match.group('port')) > 65535:
        raise ConfigError(f'{OWNER_RAIL_RULE}; the value in {config_path()} is not')
    return '127.0.0.1', int(match.group('port')), '/a2ui'


def owner_rail_host_name_of(data):
    """The label of the key ownerRailHostName (valid_pwa_label, at most OWNER_RAIL_HOST_MAX characters); None when the
    key is absent or null. Raises ConfigError for any other value, also for a control character anywhere in the raw
    string."""
    value = data.get(OWNER_RAIL_HOST_KEY)
    if value is None:
        return None
    if isinstance(value, str) and re.search(r'[\x00-\x1f\x7f-\x9f]', value):
        raise ConfigError(f'{OWNER_RAIL_HOST_RULE}; the value in {config_path()} is not')
    label = valid_pwa_label(value)
    if label is None or len(label) > OWNER_RAIL_HOST_MAX:
        raise ConfigError(f'{OWNER_RAIL_HOST_RULE}; the value in {config_path()} is not')
    return label


def valid_pwa_label(value):
    """A clean single-line label of 1 to 60 characters, or None."""
    if not isinstance(value, str):
        return None
    cleaned = without_format(value).strip()
    if not cleaned or len(cleaned) > 60 or re.search(r'[\x00-\x1f\x7f-\x9f]', cleaned):
        return None
    return cleaned


def valid_hex_color(value):
    """A 6-digit hex color `#rrggbb` in lower case, or None."""
    if not isinstance(value, str) or not HEX_COLOR.fullmatch(value):
        return None
    return value.lower()


def valid_other_host_url(value):
    """An https URL of another host's PWA (valid public origin plus optional safe path), or None."""
    if not isinstance(value, str) or not value.isascii() or len(value) > 256:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme.lower() != 'https' or parts.username is not None or parts.password is not None:
        return None
    if parts.query or parts.fragment:
        return None
    origin = valid_public_origin(f'https://{parts.netloc}')
    if origin is None or not PWA_PATH.fullmatch(parts.path):
        return None
    if '..' in parts.path.split('/'):
        return None
    return origin + (parts.path or '/chat')


def chat_pwa_of(data):
    """The Chatr phone PWA settings dict from `data` with safe defaults for absent or null keys. Raises ConfigError
    when a present non-null value is not valid."""
    result = dict(CHAT_PWA_DEFAULTS)
    if data.get(CHAT_PWA_NAME_KEY) is not None:
        name = valid_pwa_label(data[CHAT_PWA_NAME_KEY])
        if name is None:
            raise ConfigError(f'{CHAT_PWA_NAME_KEY} in {config_path()} is not a single-line name of 1 to 60 characters')
        result['name'] = name
    if data.get(CHAT_PWA_THEME_KEY) is not None:
        color = valid_hex_color(data[CHAT_PWA_THEME_KEY])
        if color is None:
            raise ConfigError(f'{CHAT_PWA_THEME_KEY} in {config_path()} is not a #rrggbb hex color')
        result['theme_color'] = color
    if data.get(CHAT_PWA_TINT_KEY) is not None:
        tint = valid_hex_color(data[CHAT_PWA_TINT_KEY])
        if tint is None:
            raise ConfigError(f'{CHAT_PWA_TINT_KEY} in {config_path()} is not a #rrggbb hex color')
        result['icon_tint'] = tint
    if data.get(CHAT_OTHER_HOST_URL_KEY) is not None:
        url = valid_other_host_url(data[CHAT_OTHER_HOST_URL_KEY])
        if url is None:
            raise ConfigError(f'{CHAT_OTHER_HOST_URL_KEY} in {config_path()} is not an https PWA address')
        result['other_host_url'] = url
    if data.get(CHAT_OTHER_HOST_NAME_KEY) is not None:
        other_name = valid_pwa_label(data[CHAT_OTHER_HOST_NAME_KEY])
        if other_name is None:
            raise ConfigError(f'{CHAT_OTHER_HOST_NAME_KEY} in {config_path()} is not a single-line name of 1 to 60 characters')
        result['other_host_name'] = other_name
    if result['other_host_url'] and not result['other_host_name']:
        result['other_host_name'] = urlsplit(result['other_host_url']).hostname
    return result


def app_pages_of(data):
    """The frozenset of section names in `appPages`; empty when absent or null. Raises ConfigError for a non-list or
    an unknown section name."""
    value = data.get(APP_PAGES_KEY)
    if value is None:
        return frozenset()
    if not isinstance(value, list) or not all(isinstance(item, str) and item in APP_PAGE_NAMES for item in value):
        raise ConfigError(f'{APP_PAGES_RULE}; the value in {config_path()} is not')
    return frozenset(value)


KEY_STORE_KEY = 'keyStore'
KEY_STORES = ('auto', 'keychain', 'bitwarden', 'vault', 'file')


def key_store_of(data):
    """The store of the admin key of the key keyStore: one of KEY_STORES, `auto` when the key is absent."""
    value = data.get(KEY_STORE_KEY, 'auto')
    if value not in KEY_STORES:
        raise ConfigError(f'keyStore in {config_path()} is not one of ' + ', '.join(KEY_STORES))
    return value


def retention_of(data):
    """The retention in days, or None for no retention."""
    days = data.get('retentionDays')
    if days is None:
        return None
    if type(days) is not int or not 1 <= days <= RETENTION_MAX:
        raise ConfigError(f'retentionDays in {config_path()} is not a number from 1 to {RETENTION_MAX}')
    return days


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def iso(moment):
    return moment.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_time(value):
    """A UTC datetime from an ISO 8601 text with a time zone, or None."""
    if not isinstance(value, str):
        return None
    # Python 3.9 and 3.10 refuse the `Z` form that iso() writes; `+00:00` is the same time.
    if value.endswith('Z'):
        value = value[:-1] + '+00:00'
    try:
        moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def last_change(meta):
    """The time of the last change of an artifact: `updatedAt` when it is valid, else `createdAt`; or None."""
    return parse_time(meta.get('updatedAt')) or parse_time(meta.get('createdAt'))


def expiry(meta, days):
    """The expiry time of an artifact as text: `never`, or the ISO time. Retention counts from the last change."""
    changed = last_change(meta)
    if days is None or changed is None:
        return 'never'
    try:
        return iso(changed + datetime.timedelta(days=days))
    except OverflowError:
        # A createdAt near the year 9999: the expiry is after the last date that Python can hold.
        return 'never'


def artifact_dir(store, slug):
    """The path of the directory of an artifact in the store, or None for a slug that is not valid.

    A valid slug is a full match of SLUG: no `/`, no `.`. The prefix check of the normalized path repeats that rule
    in the form that a path scanner reads as a guard."""
    if not isinstance(slug, str) or not SLUG.fullmatch(slug):
        return None
    base = os.path.join(os.path.normpath(store), '')
    path = os.path.normpath(os.path.join(base, slug))
    if not path.startswith(base):
        return None
    return path


def read_member(store, slug, name, limit=MAX_BYTES):
    """The bytes of one regular file of an artifact directory, or None.

    No symlink is followed: not at the artifact directory and not at the file. A slug that is not valid reads
    nothing."""
    path = artifact_dir(store, slug)
    if path is None:
        return None
    try:
        folder = os.open(path, NOFOLLOW | os.O_DIRECTORY)
        try:
            fd = os.open(name, NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        finally:
            os.close(folder)
        with os.fdopen(fd, 'rb') as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            data = handle.read(limit + 1)
    except OSError:
        return None
    return data if len(data) <= limit else None


def read_meta(store, slug):
    """The facts of one artifact as a dict, or None when `meta.json` cannot be read or is not valid."""
    raw = read_member(store, slug, META, limit=META_LIMIT)
    try:
        meta = json.loads(raw.decode('utf-8')) if raw is not None else None
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get('slug') != slug or parse_time(meta.get('createdAt')) is None:
        return None
    return meta


def artifacts(store):
    """The facts of each valid artifact of the store, newest first (by `createdAt`, then by slug)."""
    try:
        names = os.listdir(store)
    except OSError:
        return []
    found = [meta for meta in (read_meta(store, name) for name in names if SLUG.fullmatch(name)) if meta]
    return sorted(found, key=lambda meta: (parse_time(meta['createdAt']), meta['slug']), reverse=True)


def revision(meta):
    """The number of replaces of an artifact: `revision` when it is a whole number from 0, else 0. An artifact
    without the key counts as 0."""
    value = meta.get('revision')
    return value if type(value) is int and value >= 0 else 0


def version(meta):
    """The version of one artifact for the live pages: the time of the last change (the text of `updatedAt` when it
    is valid, else `createdAt`), then ` r<revision>` when the revision is above 0. The times have whole seconds; the
    revision tells two replaces in one second apart."""
    updated = meta.get('updatedAt')
    changed = updated if parse_time(updated) else meta['createdAt']
    count = revision(meta)
    return f'{changed} r{count}' if count else changed


def archived(meta):
    return parse_time(meta.get('archivedAt')) is not None


def state(items, retention=''):
    """One value that changes when the list of artifacts, one artifact or the retention text changes: a hash of the
    slugs, their created times, versions, archive status, thumbnail keys and the retention text."""
    facts = sorted((meta['slug'], meta['createdAt'], version(meta), archived(meta), meta.get('_thumbnail'))
                   for meta in items)
    return hashlib.sha256(json.dumps([retention, facts]).encode('utf-8')).hexdigest()[:24]


def artifact_meta(store, slug):
    """The facts of one artifact, or None. An artifact is a directory directly inside the store, not a symlink,
    whose name is a valid slug and whose `meta.json` can be read and names that slug."""
    path = artifact_dir(store, slug)
    if path is None:
        return None
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return None
    except OSError:
        return None
    return read_meta(store, slug)


def expired(store, days, now):
    """The slugs of the artifacts whose last change is older than `days` at `now`. None days: no artifact expires.

    An unreadable `meta.json` keeps its artifact."""
    if days is None:
        return []
    limit = now - datetime.timedelta(days=days)
    try:
        names = os.listdir(store)
    except OSError:
        return []
    found = []
    for name in names:
        meta = artifact_meta(store, name)
        if meta is not None and last_change(meta) < limit:
            found.append(name)
    return found


def discard(store, slug):
    """Rename the directory of an artifact to a scratch name inside the store, then remove that directory. The
    rename takes the artifact out of the list in one step; a scratch name starts with `.` and is never a slug.
    A failed rename raises OSError and changes nothing. Return None, or the path of the scratch directory when it
    could not be removed: it stays. shutil.rmtree follows no symlink."""
    scratch = os.path.join(store, '.delete-' + secrets.token_hex(8))
    os.rename(os.path.join(store, slug), scratch)
    try:
        shutil.rmtree(scratch)
    except OSError:
        return scratch
    return None


def sweep(store, days, now):
    """Delete the artifacts older than `days`. Return the deleted slugs and the scratch directories that stay (see
    discard).

    For each chosen artifact, the sweep takes the lock of replace_artifact, reads the facts again and checks the
    limit again. So an artifact that a replace renewed after the choice stays."""
    gone, left = [], []
    if days is None:
        return gone, left
    limit = now - datetime.timedelta(days=days)
    for slug in expired(store, days, now):
        try:
            # No symlink: the open of a link fails.
            folder = os.open(os.path.join(store, slug), NOFOLLOW | os.O_DIRECTORY)
        except OSError:
            continue
        try:
            fcntl.flock(folder, fcntl.LOCK_EX)
            meta = artifact_meta(store, slug)
            if meta is None or not last_change(meta) < limit:
                continue
            scratch = discard(store, slug)
        except OSError:
            continue
        finally:
            os.close(folder)
        gone.append(slug)
        if scratch:
            left.append(scratch)
    return gone, left


# ---------------------------------------------------------------------------
# The title from the content
# ---------------------------------------------------------------------------
def without_format(value):
    """`value` without the Unicode format characters (category Cf), for example the bidirectional controls and the
    zero-width characters: they show nothing, or they turn the text around them."""
    return ''.join(char for char in value if unicodedata.category(char) != 'Cf')


def clean_title(value, limit=TITLE):
    """One line of at most `limit` characters: the format characters go (without_format), then each run of control
    characters (C0 and C1) and white space becomes one space."""
    if not isinstance(value, str):
        return ''
    return re.sub(r'[\x00-\x1f\x7f-\x9f\s]+', ' ', without_format(value)).strip()[:limit]


def first_kept(text):
    """The index of the first character of `text` that clean_title keeps at the start of a title, else len(text):
    white space, control characters and format characters go."""
    return next((index for index, char in enumerate(text) if not (
        char.isspace() or char <= '\x1f' or '\x7f' <= char <= '\x9f' or unicodedata.category(char) == 'Cf')),
        len(text))


class _TitleFound(Exception):
    """The parse has a title and stops."""


class _TitleParser(HTMLParser):
    """The text of the first <title> element (outside an inline SVG) and of the first <h1> element. Tags inside are
    dropped; the text of a script or a style is not kept. An element keeps at most TITLE_TEXT characters from its
    first character that clean_title keeps (first_kept): there it ends. The parse stops when the title is known: at
    the end of a <title> with text, or at the end of both."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = self.h1 = self.inside = None
        self.parts = []
        self.room = self.skip = self.svg = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        elif tag == 'svg':
            self.svg += 1
        elif self.inside is None and ((tag == 'title' and self.title is None and not self.svg)
                                      or (tag == 'h1' and self.h1 is None)):
            self.inside, self.parts, self.room = tag, [], TITLE_TEXT

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        elif tag == 'svg':
            self.svg = max(0, self.svg - 1)
        elif tag == self.inside:
            self.end()

    def handle_data(self, data):
        if self.inside and not self.skip:
            if not self.parts:
                data = data[first_kept(data):]
                if not data:
                    return
            self.parts.append(data[:self.room])
            self.room -= len(data)
            if self.room <= 0:
                self.end()

    def end(self):
        tag, self.inside = self.inside, None
        setattr(self, tag, ''.join(self.parts))
        if clean_title(self.title) or (self.title is not None and self.h1 is not None):
            raise _TitleFound()


def html_title(text):
    parser = _TitleParser()
    try:
        parser.feed(text)
        parser.close()
    except _TitleFound:
        pass
    if parser.inside:  # an element that the file does not close: its text up to the end
        setattr(parser, parser.inside, ''.join(parser.parts))
    return parser.title if clean_title(parser.title) else parser.h1


FENCE = re.compile(r' {0,3}(`{3,}|~{3,})')


def heading_text(line):
    """The text of an ATX heading line (1 to 6 `#`, at most 3 spaces before them, then a space, a tab or the end),
    without a closing run of `#`; None for another line. No regular expression: the cost is linear."""
    body = line.lstrip(' ')
    marks = len(body) - len(body.lstrip('#'))
    rest = body[marks:]
    if len(line) - len(body) > 3 or not 1 <= marks <= 6 or rest[:1] not in ('', ' ', '\t'):
        return None
    text = rest.strip(' \t')
    bare = text.rstrip('#')
    if bare != text and (not bare or bare[-1] in ' \t'):
        text = bare.rstrip(' \t')
    return text


def inline_text(text):
    """The text of a Markdown heading without its inline marks: a link or an image `[text](url)` gives its text;
    `*`, backticks and a `_` at the edge of a word go. One pass from left to right: each search starts where the last
    one ended, so the cost is linear."""
    parts, start = [], 0
    while True:
        opening = text.find('[', start)
        closing = text.find(']', opening + 1) if opening >= 0 else -1
        if closing < 0:
            break
        if not text.startswith('(', closing + 1):
            # No link starts between `opening` and `closing`: each one would end at this `]`.
            parts.append(text[start:closing + 1])
            start = closing + 1
            continue
        end = text.find(')', closing + 2)
        if end < 0:
            break
        image = opening > start and text[opening - 1] == '!'
        parts.extend((text[start:opening - image], text[opening + 1:closing]))
        start = end + 1
    text = (''.join(parts) + text[start:]).translate({ord('*'): None, ord('`'): None})

    def edge(run):
        before, after = run.start() - 1, run.end()
        inside = before >= 0 and after < len(text) and text[before].isalnum() and text[after].isalnum()
        return run.group() if inside else ''
    return html.unescape(re.sub('_+', edge, text))


def markdown_title(text):
    """The `title:` line of a front matter block at the top, else the first ATX heading outside a fenced code
    block, else None."""
    lines = text.lstrip('﻿').splitlines()
    if lines and lines[0].rstrip() == '---':
        end = next((n for n, line in enumerate(lines[1:], 1) if line.rstrip() in ('---', '...')), None)
        if end is not None:
            for line in lines[1:end]:
                if line.startswith('title:'):
                    value = line[6:6 + TITLE_TEXT].strip(' \t')
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
                        value = value[1:-1]
                    if clean_title(value):
                        return value
                    break
            lines = lines[end + 1:]
    fence = None
    for line in lines:
        match = FENCE.match(line)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                    and not line[match.end():].strip():
                fence = None
        elif match:
            fence = match.group(1)
        else:
            heading = heading_text(line[:TITLE_TEXT])
            if heading:
                return inline_text(heading)
    return None


def name_forms(file_name):
    """The file name and its stem, stripped and in case-folded form."""
    if not isinstance(file_name, str):
        return set()
    return {form for form in (file_name.strip().casefold(), Path(file_name).stem.strip().casefold()) if form}


def content_title(raw, kind, file_name=None):
    """The title of an artifact from its content, or None. HTML: the first <title>, else the first <h1>. Markdown:
    the `title:` line of a front matter block at the top, else the first ATX heading outside a fenced code block.
    Only the first TITLE_HEAD bytes count. The title is one line of at most TITLE characters (clean_title). An empty
    title, or one that equals the file name or its stem (case not counted), is None. The content is not trusted
    text: an error of the parse is None too, for example the AssertionError of html.parser on a bad declaration."""
    if kind not in ('text/html', 'text/markdown'):
        return None
    head = raw[:TITLE_HEAD]
    text = head.decode('utf-8', 'replace') if isinstance(head, bytes) else str(head)
    try:
        title = clean_title(html_title(text) if kind == 'text/html' else markdown_title(text))
    except Exception:
        return None
    if not title or title.casefold() in name_forms(file_name):
        return None
    return title


def file_name_title(meta):
    """True when the title of an artifact is empty, or is its file name or the stem of it (case not counted): the
    title of an upload with no --title before the title came from the content."""
    title = meta.get('title')
    title = title.strip().casefold() if isinstance(title, str) else ''
    return not title or title in name_forms(meta.get('fileName'))


def title_from(meta):
    """The origin of the title of an artifact: the key titleFrom (GIVEN, CONTENT or FILE). A record from before the
    key has none: its title counts as FILE when file_name_title says so, else its origin is not known (None)."""
    if 'titleFrom' not in meta:
        return FILE if file_name_title(meta) else None
    return meta['titleFrom']


def proposed_title(store, meta):
    """The title from the stored content of an artifact with a FILE title (title_from), else None."""
    if title_from(meta) != FILE:
        return None
    raw = read_member(store, meta['slug'], SOURCE)
    return None if raw is None else content_title(raw, meta.get('contentType'), meta.get('fileName'))


def make_store(store):
    Path(store).mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(store, 0o700)


def add_artifact(store, raw, file_name, content_type, title, repo, origin=None):
    """Write one artifact into the store and return its facts. `origin` is the key titleFrom: GIVEN, CONTENT or FILE.

    The CLI builds the directory under a scratch name inside the store, then renames it to its slug: the server
    never lists a half-written artifact. A scratch name starts with `.` and is never a slug."""
    make_store(store)
    scratch = tempfile.mkdtemp(dir=store, prefix='.upload-')
    try:
        for _ in range(10):
            slug = secrets.token_urlsafe(24)
            # No slug starts with `-`, so the CLI never reads one as an option.
            if not slug.startswith('-') and not os.path.lexists(os.path.join(store, slug)):
                break
        meta = {'slug': slug, 'title': title, 'fileName': file_name, 'contentType': content_type, 'repo': repo,
                'createdAt': iso(now_utc()), 'byteSize': len(raw)}
        if origin is not None:
            meta['titleFrom'] = origin
        for name, data in ((SOURCE, raw), (META, meta_bytes(meta))):
            fd = os.open(os.path.join(scratch, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
        os.rename(scratch, os.path.join(store, slug))
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    return meta


class NotAnArtifact(Exception):
    """A slug that names no artifact of the store."""


class RecordTooLarge(OSError):
    """A meta.json that would be larger than META_LIMIT, so read_meta could not read it: nothing is written."""


def meta_bytes(meta):
    """The bytes of meta.json for `meta`. RecordTooLarge when they are more than META_LIMIT."""
    data = (json.dumps(meta, indent=2) + '\n').encode('utf-8')
    if len(data) > META_LIMIT:
        raise RecordTooLarge(errno.EFBIG, f'meta.json would be {len(data)} bytes, more than the {META_LIMIT} bytes '
                                          'that a read takes; nothing written')
    return data


def stage(folder, data, mode=0o600):
    """Write a new regular file beside the destination. Return its name for os.replace."""
    scratch = '.replace-' + secrets.token_hex(8)
    fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            os.fchmod(handle.fileno(), mode)
    except BaseException:
        os.unlink(scratch, dir_fd=folder)
        raise
    return scratch


# The store directory is the durable queue. An insert renames a directory into it. A replace or restore touches it.
# Only servr renders, so uploads (also over SSH and while servr is off) never wait.
THUMBNAIL_LIMIT = 128 * 1024


def notify_thumbnail_worker(store):
    try:
        os.utime(store, None)
    except OSError:
        pass  # A missed notification must not fail a committed write. Startup also checks for missing pictures.


def thumbnail_key(meta):
    return hashlib.sha256(version(meta).encode()).hexdigest()[:24]


def thumbnail_name(key):
    return f'thumb-{key}.jpg'


def thumbnail_exists(store, meta):
    try:
        folder = os.open(artifact_dir(store, meta['slug']), NOFOLLOW | os.O_DIRECTORY)
        try:
            info = os.stat(thumbnail_name(thumbnail_key(meta)), dir_fd=folder, follow_symlinks=False)
            return stat.S_ISREG(info.st_mode) and 0 < info.st_size <= THUMBNAIL_LIMIT
        finally:
            os.close(folder)
    except OSError:
        return False


def read_thumbnail(store, slug, key):
    """Read only a current thumbnail of an unarchived artifact with a readable regular source."""
    path = artifact_dir(store, slug)
    if path is None:
        return None
    try:
        folder = os.open(path, NOFOLLOW | os.O_DIRECTORY)
        try:
            fcntl.flock(folder, fcntl.LOCK_SH)
            meta = read_meta(store, slug)
            if (not meta or archived(meta) or meta.get('contentType') not in ('text/html', 'text/markdown')
                    or key != thumbnail_key(meta)):
                return None
            fd = os.open(SOURCE, NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                    return None
            finally:
                os.close(fd)
            return read_member(store, slug, thumbnail_name(key), THUMBNAIL_LIMIT)
        finally:
            os.close(folder)
    except OSError:
        return None


def render_thumbnail(kind, source):
    """The only render path. No shell, inherited environment, host network, home, store, or fallback outside bwrap."""
    script = Path(__file__).resolve().with_name('artifactr_thumbnail.py')
    cmd = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session']
    for lib in ('/usr/lib', '/usr/lib64', '/usr/bin/python3', '/etc/fonts', '/usr/share/fonts'):
        cmd.extend(('--ro-bind', lib, lib))
    cmd.extend(('--symlink', 'usr/lib64', '/lib64', '--symlink', 'usr/lib', '/lib', '--dev', '/dev',
                '--tmpfs', '/tmp', '--ro-bind', str(script), '/render.py', '--',
                '/usr/bin/python3', '-I', '-B', '/render.py', kind))
    env = {'QT_QPA_PLATFORM': 'offscreen', 'LC_ALL': 'C.UTF-8', 'MALLOC_ARENA_MAX': '1'}
    done = subprocess.run(cmd, cwd='/', env=env,
                          input=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True)
    data = done.stdout
    if len(data) > THUMBNAIL_LIMIT or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        return None
    return data


def make_thumbnail(store, meta):
    """Return true for a cached picture or a render attempt. A skipped archive can still render on restore."""
    slug, kind = meta['slug'], meta.get('contentType')
    if archived(meta) or kind not in ('text/html', 'text/markdown'):
        return False
    if thumbnail_exists(store, meta):
        return True
    attempted = False
    key = thumbnail_key(meta)
    try:
        folder = os.open(artifact_dir(store, slug), NOFOLLOW | os.O_DIRECTORY)
        try:
            fcntl.flock(folder, fcntl.LOCK_SH)
            current = read_meta(store, slug)
            if not current or archived(current) or thumbnail_key(current) != key:
                return False
            original = os.stat(SOURCE, dir_fd=folder, follow_symlinks=False)
            source = read_member(store, slug, SOURCE)
            fcntl.flock(folder, fcntl.LOCK_UN)
            if source is None:
                return False
            attempted = True
            data = render_thumbnail(kind, source)
            if not data:
                return True
            fcntl.flock(folder, fcntl.LOCK_EX)
            current = read_meta(store, slug)
            if not current or archived(current) or thumbnail_key(current) != key:
                return False
            # A failed metadata rename can leave a new source with the old version.
            latest = os.stat(SOURCE, dir_fd=folder, follow_symlinks=False)
            if os.path.samestat(original, latest):
                scratch = stage(folder, data)
                try:
                    os.replace(scratch, thumbnail_name(key), src_dir_fd=folder, dst_dir_fd=folder)
                except OSError:
                    os.unlink(scratch, dir_fd=folder)
                    raise
        finally:
            os.close(folder)
    except (OSError, subprocess.SubprocessError):
        # A missing tool, a timeout, a failed render or a store error leaves the tile in place.
        pass
    return attempted


def thumbnail_worker(store, stop):
    """One startup pass and one pass per batch of changes. Try a failed version only once per server run."""
    stamp, tried = None, {}
    while not stop.is_set():
        try:
            changed = os.stat(store).st_mtime_ns
            if changed != stamp:
                stamp = changed
                items = [meta for meta in artifacts(store) if not archived(meta)]
                for meta in sorted(items, key=last_change, reverse=True):
                    if stop.is_set() or os.stat(store).st_mtime_ns != stamp:
                        break
                    slug = meta['slug']
                    if tried.get(slug) != version(meta) and make_thumbnail(store, meta):
                        tried[slug] = version(meta)
                tried = {m['slug']: tried[m['slug']] for m in items if m['slug'] in tried}
        except OSError:
            stamp = None
        stop.wait(1)


def set_archived(store, slug, target):
    path = artifact_dir(store, slug)
    if path is None or artifact_meta(store, slug) is None:
        raise NotAnArtifact(slug)
    folder = os.open(path, NOFOLLOW | os.O_DIRECTORY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        meta = read_meta(store, slug)
        if meta is None:
            raise NotAnArtifact(slug)
        if archived(meta) == target:
            return
        if target:
            meta['archivedAt'] = iso(now_utc())
        else:
            del meta['archivedAt']
        write_meta(folder, meta)
        if not target:
            notify_thumbnail_worker(store)
    finally:
        os.close(folder)


def write_meta(folder, meta):
    """Replace `meta.json` of the open artifact directory `folder` in one step; the file keeps its mode. The caller
    holds the lock of the directory. A record over META_LIMIT raises RecordTooLarge, and the old file stays."""
    data = meta_bytes(meta)
    mode = stat.S_IMODE(os.stat(META, dir_fd=folder, follow_symlinks=False).st_mode)
    scratch = stage(folder, data, mode)
    try:
        os.replace(scratch, META, src_dir_fd=folder, dst_dir_fd=folder)
    except BaseException:
        os.unlink(scratch, dir_fd=folder)
        raise


def retitle_artifact(store, slug):
    """Give an artifact with a FILE title the title of its content (proposed_title). Return (old title, new title),
    or None when the title stays. Only `title` changes, and titleFrom becomes CONTENT: the slug, the bytes, the
    times, the revision, the repo and the archive status stay, so the version stays too. The facts and the bytes are
    read again under the lock of replace_artifact, so a replace and this write stay apart. A record that would be
    too large raises RecordTooLarge and stays."""
    path = artifact_dir(store, slug)
    if path is None or artifact_meta(store, slug) is None:
        raise NotAnArtifact(slug)
    folder = os.open(path, NOFOLLOW | os.O_DIRECTORY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        meta = read_meta(store, slug)
        if meta is None:
            raise NotAnArtifact(slug)
        title = proposed_title(store, meta)
        if title is None:
            return None
        old, meta['title'], meta['titleFrom'] = meta.get('title'), title, CONTENT
        write_meta(folder, meta)
    finally:
        os.close(folder)
    return old, title


def archive_artifact(store, slug):
    set_archived(store, slug, True)


def restore_artifact(store, slug):
    set_archived(store, slug, False)


def replace_artifact(store, slug, raw, file_name, content_type, title=None, repo=None, keep_repo=True,
                     found_title=None):
    """Store new bytes under an existing slug and return the new facts.

    `slug` and `createdAt` stay; `updatedAt` is now; `revision` is the old revision plus 1; the file name, the
    content type and the size come from the new file. A `title` is GIVEN. The title and a present titleFrom stay
    when `title` is None, also a null or an unknown value, but a FILE title (title_from) takes `found_title`, the
    title of the new content, when there is one: then titleFrom is CONTENT. A record with no titleFrom gets FILE
    when title_from says so, else no key. The repo stays when `keep_repo` is true.

    Both new files are written beside the old ones first. A failure there removes them and changes nothing. Then
    os.replace moves `source` and then `meta.json` over the old files. A reader gets each file whole, old or new;
    between the two moves it gets the new bytes with the old facts. When the second move fails, the artifact keeps
    the new bytes with the old facts, and the error goes to the caller. A lock on the artifact directory keeps two
    replaces of one slug, and a replace and the sweep, apart."""
    if artifact_meta(store, slug) is None:
        raise NotAnArtifact(slug)
    folder = os.open(os.path.join(store, slug), NOFOLLOW | os.O_DIRECTORY)
    # The scratch files that are not moved yet: name -> scratch name.
    scratches = {}
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        old = read_meta(store, slug)
        if old is None:
            raise NotAnArtifact(slug)
        origin = GIVEN if title is not None else title_from(old)
        if title is None:
            if origin == FILE and found_title:
                title, origin = found_title, CONTENT
            else:
                title = old.get('title')
        meta = {'slug': slug, 'title': title, 'fileName': file_name,
                'contentType': content_type, 'repo': old.get('repo') if keep_repo else repo,
                'createdAt': old['createdAt'], 'updatedAt': iso(now_utc()), 'revision': revision(old) + 1,
                'byteSize': len(raw)}
        if origin is not None or 'titleFrom' in old:
            meta['titleFrom'] = origin
        if archived(old):
            meta['archivedAt'] = old['archivedAt']
        for name, data in ((SOURCE, raw), (META, meta_bytes(meta))):
            scratches[name] = stage(folder, data)
        # Invalidate first: even if only the source rename succeeds, the old picture must not be readable.
        try:
            os.unlink(thumbnail_name(thumbnail_key(old)), dir_fd=folder)
        except FileNotFoundError:
            pass
        for name in (SOURCE, META):
            os.replace(scratches[name], name, src_dir_fd=folder, dst_dir_fd=folder)
            del scratches[name]
        notify_thumbnail_worker(store)
    finally:
        for scratch in scratches.values():
            try:
                os.unlink(scratch, dir_fd=folder)
            except OSError:
                pass
        os.close(folder)
    return meta


def delete_artifacts(store, slugs, deleted=lambda slug, left: None):
    """Delete the named artifacts with discard and call `deleted(slug, left)` after each one; `left` is None, or the
    path of the scratch directory that stays. Each slug is checked first: when one names no artifact (see
    artifact_meta), NotAnArtifact names it and nothing is deleted. A failed rename raises OSError; that artifact
    and the next ones stay."""
    slugs = list(dict.fromkeys(slugs))
    for slug in slugs:
        if artifact_meta(store, slug) is None:
            raise NotAnArtifact(slug)
    for slug in slugs:
        deleted(slug, discard(store, slug))

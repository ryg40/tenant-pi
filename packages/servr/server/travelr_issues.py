"""Travelr tracker issue reader, token guard, settings validator, and local issue cache.

Reads issues from configured tracker API endpoints (`/api/v1/repos/<owner>/<repo>/issues`) using
HTTP GET requests only, authenticates with a private token file read only at request time, and
stores cleaned issue data atomically in `<state folder of servr>/travelr/issues.json`.

Python 3 standard library only. The local web server never imports this module.
"""
from datetime import timedelta
import errno
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import sys
import time
import unicodedata
from urllib.parse import urlsplit

SERVER_DIR = Path(os.path.realpath(__file__)).parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import artifactr_store as store_lib  # noqa: E402
import travelr_records as records_lib  # noqa: E402

ISSUES_FILE = 'issues.json'
ISSUES_SCHEMA_VERSION = 1
TOKEN_FILE_NAME = 'tracker-token'

DEFAULT_STALE_ISSUE_DAYS = records_lib.DEFAULT_STALE_ISSUE_DAYS
MIN_STALE_ISSUE_DAYS = 1
MAX_STALE_ISSUE_DAYS = 3650

DEFAULT_REFRESH_MINUTES = 30
MIN_REFRESH_MINUTES = 1
MAX_REFRESH_MINUTES = 1440

PAGE_LIMIT = 50
MAX_PAGES = 20
MAX_LINKED_CLOSED_LOOKUPS = 100
REQUEST_TIMEOUT_SECONDS = 20
# The time limit of one read of one repository, over all its requests.
REPO_TIME_LIMIT_SECONDS = 120
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_TOKEN_BYTES = 4096

MAX_ISSUE_TITLE_CHARS = 200
MAX_ISSUE_BODY_EXCERPT_CHARS = 1200
MAX_LABEL_CHARS = 60
MAX_LABELS = 20
MAX_ERROR_CHARS = 200

ALLOWED_TOKEN_MODES = (0o600, 0o400)
ISSUE_CONFIG_KEYS = frozenset({'trackers', 'staleIssueDays', 'issueRefreshMinutes', 'trackerTokenFile'})
TRACKER_ENTRY_KEYS = frozenset({'api'})

API_PATH_RE = re.compile(r'^(?:/[A-Za-z0-9._-]+)*/api/v1/repos/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)$')
NONBLOCK = getattr(os, 'O_NONBLOCK', 0)


class TokenFileError(ValueError):
    """The tracker token file is a symlink, wrong type, wrong owner, wrong mode, or invalid.

    Error messages name the path and fix, never the token value.
    """


class TrackerReadError(RuntimeError):
    """A tracker request failed or returned invalid data. Never contains the token."""


def _has_control(text):
    return any(ch in records_lib.LINE_BREAK_CHARS or ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _reject_json_constant(token):
    raise ValueError(f'non-standard JSON constant: {token}')


def _is_loopback_host(hostname):
    if not hostname:
        return False
    low = hostname.lower()
    if low == 'localhost':
        return True
    try:
        return ipaddress.ip_address(low).is_loopback
    except ValueError:
        return False


def _origin_of(url):
    """Return `(scheme, lowercase_host, effective_port)` for a parsed http(s) URL."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or '').lower()
    port = parts.port
    if port is None:
        port = 443 if scheme == 'https' else 80
    return scheme, host, port


def clean_text(value, limit):
    """One line of at most `limit` chars with control, format, and surrogate characters removed."""
    if not isinstance(value, str):
        return ''
    filtered = ''.join(
        ' ' if (ch in records_lib.LINE_BREAK_CHARS or unicodedata.category(ch) == 'Cc')
        else '' if unicodedata.category(ch) in ('Cf', 'Cs')
        else ch
        for ch in value
    )
    return re.sub(r'[ \t\r\n\f\v]+', ' ', filtered).strip()[:limit]


# ---------------------------------------------------------------------------
# Configuration validation
# ---------------------------------------------------------------------------
def validate_tracker_api(value):
    """Validate and normalize one repository tracker API base URL.

    Allows `https` only (except `http` for a loopback address), requires a path ending in
    `/api/v1/repos/<owner>/<repo>`, and forbids userinfo, queries, fragments, whitespace, and
    control characters. Returns the normalized URL without trailing slash, or raises ValueError.
    """
    if not isinstance(value, str) or not value:
        raise ValueError('must be a non-empty URL string')
    if _has_control(value) or any(ch.isspace() for ch in value):
        raise ValueError('must not contain whitespace or control characters')
    if '?' in value or '#' in value or '\\' in value:
        raise ValueError('must not contain a query, fragment, or backslash')
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError('is not a valid URL') from None
    if parts.query or parts.fragment:
        raise ValueError('must not contain a query or fragment')
    if parts.username is not None or parts.password is not None or '@' in parts.netloc:
        raise ValueError('must not contain a user part')
    scheme = parts.scheme.lower()
    host = (parts.hostname or '').lower()
    if not host:
        raise ValueError('must name a host')
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('port must be from 1 to 65535')
    if scheme == 'https':
        pass
    elif scheme == 'http' and _is_loopback_host(host):
        pass
    else:
        raise ValueError('must use https (or http for a loopback address)')

    clean_path = parts.path[:-1] if parts.path.endswith('/') else parts.path
    if not API_PATH_RE.fullmatch(clean_path):
        raise ValueError('path must have the form /api/v1/repos/<owner>/<repo>')
    if any(seg in ('.', '..') for seg in clean_path.split('/')[1:]):
        raise ValueError('path must not contain dot segments')

    formatted_host = f'[{host}]' if ':' in host else host
    netloc = f'{formatted_host}:{port}' if port is not None else formatted_host
    return f'{scheme}://{netloc}{clean_path}'


def validate_issue_config(raw, path):
    """Validate tracker/issue keys inside the `travelr` object of config.json.

    Raises `store_lib.ConfigError` on invalid values. Does not check runner-only keys.
    """
    cfg = {
        'trackers': {},
        'staleIssueDays': DEFAULT_STALE_ISSUE_DAYS,
        'issueRefreshMinutes': DEFAULT_REFRESH_MINUTES,
        'trackerTokenFile': None,
    }
    if not isinstance(raw, dict):
        raise store_lib.ConfigError(f'travelr in {path} must be a JSON object')

    if 'trackers' in raw:
        trackers_raw = raw['trackers']
        if not isinstance(trackers_raw, dict):
            raise store_lib.ConfigError(f'travelr.trackers in {path} must be a JSON object')
        cleaned_trackers = {}
        for repo_name, entry in trackers_raw.items():
            if (not isinstance(repo_name, str) or not repo_name.strip() or _has_control(repo_name)
                    or '/' in repo_name or '\\' in repo_name or repo_name in ('.', '..')):
                raise store_lib.ConfigError(
                    f'travelr.trackers in {path} has an invalid repository name {repo_name!r}'
                )
            if not isinstance(entry, dict):
                raise store_lib.ConfigError(f'travelr.trackers.{repo_name} in {path} must be a JSON object')
            unknown = sorted(set(entry.keys()) - TRACKER_ENTRY_KEYS)
            if unknown:
                raise store_lib.ConfigError(
                    f'unknown key(s) under travelr.trackers.{repo_name} in {path}: {", ".join(unknown)}'
                )
            if 'api' not in entry:
                raise store_lib.ConfigError(f'travelr.trackers.{repo_name}.api in {path} is required')
            try:
                api_url = validate_tracker_api(entry['api'])
            except ValueError as error:
                raise store_lib.ConfigError(
                    f'travelr.trackers.{repo_name}.api in {path} {error}'
                ) from None
            cleaned_trackers[repo_name] = {'api': api_url}
        cfg['trackers'] = cleaned_trackers

    if 'staleIssueDays' in raw:
        val = raw['staleIssueDays']
        if type(val) is not int or not MIN_STALE_ISSUE_DAYS <= val <= MAX_STALE_ISSUE_DAYS:
            raise store_lib.ConfigError(
                f'travelr.staleIssueDays in {path} must be an integer from '
                f'{MIN_STALE_ISSUE_DAYS} to {MAX_STALE_ISSUE_DAYS}'
            )
        cfg['staleIssueDays'] = val

    if 'issueRefreshMinutes' in raw:
        val = raw['issueRefreshMinutes']
        if type(val) is not int or not MIN_REFRESH_MINUTES <= val <= MAX_REFRESH_MINUTES:
            raise store_lib.ConfigError(
                f'travelr.issueRefreshMinutes in {path} must be an integer from '
                f'{MIN_REFRESH_MINUTES} to {MAX_REFRESH_MINUTES}'
            )
        cfg['issueRefreshMinutes'] = val

    if 'trackerTokenFile' in raw:
        val = raw['trackerTokenFile']
        if not isinstance(val, str) or not val.strip() or not os.path.isabs(val) or _has_control(val):
            raise store_lib.ConfigError(
                f'travelr.trackerTokenFile in {path} must be an absolute single-line path'
            )
        cfg['trackerTokenFile'] = val

    return cfg


def load_issue_config(data=None):
    """Load and validate the tracker/issue settings from servr config.json (or `data`)."""
    if data is None:
        data = store_lib.load_config()
    if 'travelr' not in data:
        return {
            'trackers': {},
            'staleIssueDays': DEFAULT_STALE_ISSUE_DAYS,
            'issueRefreshMinutes': DEFAULT_REFRESH_MINUTES,
            'trackerTokenFile': None,
        }
    return validate_issue_config(data['travelr'], store_lib.config_path())


# ---------------------------------------------------------------------------
# Token file inspection (stat only) and request-time read
# ---------------------------------------------------------------------------
def default_token_path():
    """Default tracker token path beside servr config.json."""
    return store_lib.config_path().parent / TOKEN_FILE_NAME


def resolve_token_path(cfg):
    """Configured `trackerTokenFile` path, or the default path beside config.json."""
    override = cfg.get('trackerTokenFile') if isinstance(cfg, dict) else None
    return Path(override) if override else default_token_path()


def _check_token_stat(path, st):
    if stat.S_ISLNK(st.st_mode):
        raise TokenFileError(
            f'{path}: tracker token file must not be a symlink; replace it with a regular file of mode 0600'
        )
    if not stat.S_ISREG(st.st_mode):
        raise TokenFileError(
            f'{path}: tracker token file must be a regular file; replace it with a regular file of mode 0600'
        )
    uid = os.geteuid()
    if st.st_uid != uid:
        raise TokenFileError(
            f'{path}: tracker token file must belong to the current user (uid {uid}); fix file ownership'
        )
    mode = stat.S_IMODE(st.st_mode)
    if mode not in ALLOWED_TOKEN_MODES:
        raise TokenFileError(
            f'{path}: tracker token file must have mode 0600 or 0400 (got {mode:04o}); run chmod 600 {path}'
        )


def inspect_token_file(path):
    """Check whether the token file exists and passes metadata rules without reading its bytes.

    Returns `('missing', None)`, `('ok', None)`, or `('invalid', reason)`.
    """
    path = Path(path)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return 'missing', None
    except OSError as error:
        return 'invalid', f'{path}: cannot inspect tracker token file ({type(error).__name__})'
    try:
        _check_token_stat(path, st)
    except TokenFileError as error:
        return 'invalid', str(error)
    return 'ok', None


def read_token_file(path):
    """Read the tracker token from `path` at request time.

    Returns `None` when `path` does not exist. Raises `TokenFileError` (naming path and fix,
    never the token value) when `path` is a symlink, not a regular file of the current user,
    readable by group or others (mode other than 0600 or 0400), empty, or invalid.
    """
    path = Path(path)
    if os.path.islink(path):
        raise TokenFileError(
            f'{path}: tracker token file must not be a symlink; replace it with a regular file of mode 0600'
        )
    try:
        fd = os.open(path, os.O_RDONLY | records_lib.NOFOLLOW | records_lib.CLOEXEC | NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise TokenFileError(
                f'{path}: tracker token file must not be a symlink; replace it with a regular file of mode 0600'
            ) from None
        raise TokenFileError(
            f'{path}: cannot open tracker token file ({type(error).__name__}); check permissions and path'
        ) from None

    try:
        st = os.fstat(fd)
        _check_token_stat(path, st)
    except BaseException:
        os.close(fd)
        raise

    try:
        with os.fdopen(fd, 'rb') as handle:
            raw = handle.read(MAX_TOKEN_BYTES + 1)
    except OSError as error:
        raise TokenFileError(
            f'{path}: cannot read tracker token file ({type(error).__name__}); check permissions and path'
        ) from None

    if len(raw) > MAX_TOKEN_BYTES:
        raise TokenFileError(
            f'{path}: tracker token file exceeds {MAX_TOKEN_BYTES} bytes; store only the token line'
        )
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise TokenFileError(
            f'{path}: tracker token file is not valid UTF-8; write a plain ASCII token'
        ) from None
    token = text.strip()
    if not token:
        raise TokenFileError(
            f'{path}: tracker token file is empty; write a valid token or remove the file'
        )
    if any(ch.isspace() or ord(ch) < 33 or ord(ch) > 126 for ch in token):
        raise TokenFileError(
            f'{path}: tracker token file must hold one ASCII token with no whitespace or control characters'
        )
    return token


# ---------------------------------------------------------------------------
# GET-only HTTP transport and issue cleaning
# ---------------------------------------------------------------------------
def safe_tracker_href(value, api_base):
    """Accept an issue html_url only when https (or loopback http) on the configured API host."""
    if not isinstance(value, str) or not value or _has_control(value) or any(ch.isspace() for ch in value):
        return ''
    try:
        parts = urlsplit(value)
        req_origin = _origin_of(value)
        api_origin = _origin_of(api_base)
    except ValueError:
        return ''
    if parts.username is not None or parts.password is not None or '@' in parts.netloc:
        return ''
    scheme, host, port = req_origin
    if not host or host != api_origin[1] or port != api_origin[2]:
        return ''
    if scheme == 'https':
        return value
    if scheme == 'http' and _is_loopback_host(host):
        return value
    return ''


def http_get_json(url, token, allowed_api, timeout=REQUEST_TIMEOUT_SECONDS, allow_404=False):
    """Send one HTTP GET request for JSON to the origin of `allowed_api`.

    Takes no HTTP method parameter: every request is GET.
    Refuses redirects (any 3xx fails without following) and never includes `token` in errors.
    """
    if not isinstance(url, str) or not url or _has_control(url) or any(ch.isspace() for ch in url):
        raise TrackerReadError('invalid request URL')
    try:
        parts = urlsplit(url)
        req_origin = _origin_of(url)
        allowed_origin = _origin_of(allowed_api)
    except ValueError:
        raise TrackerReadError('invalid request URL') from None

    if parts.username is not None or parts.password is not None or '@' in parts.netloc:
        raise TrackerReadError('request URL must not contain credentials')
    scheme, host, port = req_origin
    if req_origin != allowed_origin:
        raise TrackerReadError('request host does not match configured tracker')
    if not (scheme == 'https' or (scheme == 'http' and _is_loopback_host(host))):
        raise TrackerReadError('request scheme refused')

    target = (parts.path or '/') + ('?' + parts.query if parts.query else '')
    headers = {
        'Authorization': f'token {token}',
        'Accept': 'application/json',
        'User-Agent': 'tenant-servr-travelr',
    }
    if scheme == 'https':
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)

    try:
        conn.request('GET', target, headers=headers)
        reply = conn.getresponse()
        if allow_404 and reply.status == 404:
            return None
        if 300 <= reply.status < 400:
            raise TrackerReadError(f'redirect refused (HTTP {reply.status})')
        if reply.status != 200:
            raise TrackerReadError(f'HTTP {reply.status}')
        raw = reply.read(MAX_RESPONSE_BYTES + 1)
    except TrackerReadError:
        raise
    except (TimeoutError, socket.timeout):
        raise TrackerReadError('request timed out') from None
    except ssl.SSLError:
        raise TrackerReadError('TLS error') from None
    except (OSError, http.client.HTTPException):
        raise TrackerReadError('network error') from None
    finally:
        conn.close()

    if len(raw) > MAX_RESPONSE_BYTES:
        raise TrackerReadError('response exceeds size limit')
    try:
        return json.loads(raw.decode('utf-8'), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise TrackerReadError('invalid JSON response') from None


def _clean_issue(raw, repo, api_base):
    """Validate and clean one tracker issue dict; return None for pull requests."""
    if not isinstance(raw, dict):
        raise TrackerReadError('invalid issue entry')
    if raw.get('pull_request') is not None:
        return None

    number = raw.get('number')
    if type(number) is not int or number < 1:
        raise TrackerReadError('invalid issue number')

    raw_state = raw.get('state')
    if not isinstance(raw_state, str) or raw_state.lower() not in ('open', 'closed'):
        raise TrackerReadError('invalid issue state')
    state = raw_state.lower()

    raw_title = raw.get('title')
    if not isinstance(raw_title, str):
        raise TrackerReadError('invalid issue title')
    title = clean_text(raw_title, MAX_ISSUE_TITLE_CHARS) or 'Untitled issue'

    raw_body = raw.get('body')
    if raw_body is None:
        body_excerpt = ''
    elif not isinstance(raw_body, str):
        raise TrackerReadError('invalid issue body')
    else:
        body_excerpt = clean_text(raw_body, MAX_ISSUE_BODY_EXCERPT_CHARS)

    raw_labels = raw.get('labels')
    labels = []
    seen_labels = set()
    if raw_labels is None:
        pass
    elif not isinstance(raw_labels, list):
        raise TrackerReadError('invalid issue labels')
    else:
        for item in raw_labels:
            if isinstance(item, dict):
                name = item.get('name')
            elif isinstance(item, str):
                name = item
            else:
                raise TrackerReadError('invalid issue label')
            if isinstance(name, str):
                cleaned = clean_text(name, MAX_LABEL_CHARS)
                if cleaned and cleaned not in seen_labels:
                    seen_labels.add(cleaned)
                    labels.append(cleaned)
                    if len(labels) >= MAX_LABELS:
                        break

    raw_comments = raw.get('comments', 0)
    if raw_comments is None:
        comments = 0
    elif type(raw_comments) is not int or raw_comments < 0:
        raise TrackerReadError('invalid issue comments')
    else:
        comments = raw_comments

    raw_updated = raw.get('updated_at')
    if raw_updated is None:
        raw_updated = raw.get('created_at')
    if not isinstance(raw_updated, str):
        raise TrackerReadError('invalid issue updated_at')
    parsed_updated = store_lib.parse_time(raw_updated)
    if parsed_updated is None:
        raise TrackerReadError('invalid issue updated_at')
    updated_at = store_lib.iso(parsed_updated)

    href = safe_tracker_href(raw.get('html_url'), api_base)
    return {
        'number': number,
        'title': title,
        'bodyExcerpt': body_excerpt,
        'state': state,
        'labels': labels,
        'updatedAt': updated_at,
        'comments': comments,
        'href': href,
        'repo': repo,
    }


def fetch_repo_issues(repo, api_base, token_path, referenced_numbers=(), timeout=REQUEST_TIMEOUT_SECONDS, fetch=None):
    """Fetch all open issues plus any referenced closed issues for `repo`.

    Reads `token_path` right before each request. Returns `None` when the token file is absent.
    Raises `TokenFileError` on an invalid token file and `TrackerReadError` on any tracker error.
    """
    getter = fetch if fetch is not None else http_get_json
    by_number = {}
    seen_raw = set()
    # One read of a repository runs under the runner lock: a slow tracker must not hold it for long.
    deadline = time.monotonic() + REPO_TIME_LIMIT_SECONDS

    def check_deadline():
        if time.monotonic() > deadline:
            raise TrackerReadError('refresh time limit reached')

    for page in range(1, MAX_PAGES + 1):
        check_deadline()
        token = read_token_file(token_path)
        if token is None:
            return None
        url = f'{api_base}/issues?state=open&type=issues&limit={PAGE_LIMIT}&page={page}'
        payload = getter(url, token, api_base, timeout=timeout, allow_404=False)
        if not isinstance(payload, list):
            raise TrackerReadError('expected a JSON array of issues')
        if not payload:
            break
        new_raw = 0
        for raw in payload:
            if not isinstance(raw, dict):
                raise TrackerReadError('invalid issue entry')
            raw_num = raw.get('number')
            if type(raw_num) is int and raw_num not in seen_raw:
                seen_raw.add(raw_num)
                new_raw += 1
            cleaned = _clean_issue(raw, repo, api_base)
            if cleaned is not None:
                by_number[cleaned['number']] = cleaned
        if new_raw == 0:
            break

    missing_refs = [
        num for num in referenced_numbers
        if type(num) is int and 1 <= num <= 9_999_999 and num not in by_number
    ]
    for num in missing_refs[:MAX_LINKED_CLOSED_LOOKUPS]:
        check_deadline()
        token = read_token_file(token_path)
        if token is None:
            return None
        url = f'{api_base}/issues/{num}'
        payload = getter(url, token, api_base, timeout=timeout, allow_404=True)
        if payload is None:
            continue
        if not isinstance(payload, dict):
            raise TrackerReadError('expected a JSON issue object')
        cleaned = _clean_issue(payload, repo, api_base)
        if cleaned is not None:
            by_number[cleaned['number']] = cleaned

    return [by_number[num] for num in sorted(by_number)]


# ---------------------------------------------------------------------------
# Local store (`issues.json`) under travelr_records locking & atomic write rules
# ---------------------------------------------------------------------------
def _empty_issues_store():
    return {'schemaVersion': ISSUES_SCHEMA_VERSION, 'repos': {}}


def _validate_stored_issue(item, repo_name, source):
    if not isinstance(item, dict):
        raise records_lib.StoreError(f'{source}: issue entry for {repo_name} must be a JSON object')
    number = item.get('number')
    state = item.get('state')
    title = item.get('title')
    if type(number) is not int or number < 1:
        raise records_lib.StoreError(f'{source}: invalid issue number for {repo_name}')
    if state not in ('open', 'closed'):
        raise records_lib.StoreError(f'{source}: invalid issue state for {repo_name}#{number}')
    if not isinstance(title, str):
        raise records_lib.StoreError(f'{source}: invalid issue title for {repo_name}#{number}')
    labels = item.get('labels')
    if not isinstance(labels, list) or not all(isinstance(lbl, str) for lbl in labels):
        raise records_lib.StoreError(f'{source}: invalid issue labels for {repo_name}#{number}')
    comments = item.get('comments', 0)
    if type(comments) is not int or comments < 0:
        raise records_lib.StoreError(f'{source}: invalid issue comments for {repo_name}#{number}')
    updated_at = item.get('updatedAt', '')
    href = item.get('href', '')
    if not isinstance(updated_at, str) or not isinstance(href, str):
        raise records_lib.StoreError(f'{source}: invalid issue metadata for {repo_name}#{number}')
    cleaned = {
        'number': number,
        'title': title,
        'state': state,
        'labels': list(labels),
        'updatedAt': updated_at,
        'comments': comments,
        'href': href,
        'repo': item.get('repo') if isinstance(item.get('repo'), str) and item.get('repo') else repo_name,
    }
    if 'bodyExcerpt' in item:
        body_excerpt = item['bodyExcerpt']
        if not isinstance(body_excerpt, str):
            raise records_lib.StoreError(f'{source}: invalid issue bodyExcerpt for {repo_name}#{number}')
        cleaned['bodyExcerpt'] = body_excerpt
    return cleaned


def read_issues_store_unlocked(folder):
    """Read and validate `<folder>/issues.json` without acquiring lock. Caller holds store_lock."""
    path = Path(folder) / ISSUES_FILE
    raw = records_lib._read_text(path)
    if raw is None:
        return _empty_issues_store()
    try:
        data = json.loads(raw, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError) as error:
        raise records_lib.StoreError(f'{path}: invalid JSON ({error})') from None
    if not isinstance(data, dict):
        raise records_lib.StoreError(f'{path}: must be a JSON object')
    version = data.get('schemaVersion')
    if type(version) is not int or version != ISSUES_SCHEMA_VERSION:
        raise records_lib.StoreError(f'{path}: unsupported schemaVersion {version!r}')
    repos_raw = data.get('repos')
    if not isinstance(repos_raw, dict):
        raise records_lib.StoreError(f'{path}: repos must be a JSON object')

    cleaned_repos = {}
    for repo_name, entry in repos_raw.items():
        if not isinstance(repo_name, str) or not repo_name or not isinstance(entry, dict):
            raise records_lib.StoreError(f'{path}: invalid repo entry {repo_name!r}')
        issues_raw = entry.get('issues', [])
        if not isinstance(issues_raw, list):
            raise records_lib.StoreError(f'{path}: issues for {repo_name} must be a list')
        cleaned_issues = [_validate_stored_issue(item, repo_name, path) for item in issues_raw]
        read_at = entry.get('readAt')
        last_attempt = entry.get('lastAttemptAt')
        last_error = entry.get('lastError')
        last_error_at = entry.get('lastErrorAt')
        for fname, fval in (('readAt', read_at), ('lastAttemptAt', last_attempt),
                            ('lastError', last_error), ('lastErrorAt', last_error_at)):
            if fval is not None and not isinstance(fval, str):
                raise records_lib.StoreError(f'{path}: {repo_name}.{fname} must be a string or null')
        cleaned_repos[repo_name] = {
            'readAt': read_at,
            'lastAttemptAt': last_attempt,
            'lastError': last_error,
            'lastErrorAt': last_error_at,
            'issues': cleaned_issues,
        }
    return {'schemaVersion': ISSUES_SCHEMA_VERSION, 'repos': cleaned_repos}


def _write_issues_store_unlocked(folder, data):
    path = Path(folder) / ISSUES_FILE
    records_lib._write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def _save_repo_success(folder, repo, issues, when_iso):
    with records_lib.store_lock(folder) as locked:
        data = read_issues_store_unlocked(locked)
        data['repos'][repo] = {
            'readAt': when_iso,
            'lastAttemptAt': when_iso,
            'lastError': None,
            'lastErrorAt': None,
            'issues': list(issues),
        }
        _write_issues_store_unlocked(locked, data)


def _save_repo_error(folder, repo, reason, when_iso):
    safe_reason = clean_text(reason, MAX_ERROR_CHARS) or 'tracker read failed'
    with records_lib.store_lock(folder) as locked:
        data = read_issues_store_unlocked(locked)
        prev = data['repos'].get(repo) or {}
        data['repos'][repo] = {
            'readAt': prev.get('readAt'),
            'lastAttemptAt': when_iso,
            'lastError': safe_reason,
            'lastErrorAt': when_iso,
            'issues': list(prev.get('issues') or []),
        }
        _write_issues_store_unlocked(locked, data)


def _is_repo_due(repo_entry, ref_now, refresh_minutes):
    if not isinstance(repo_entry, dict):
        return True
    last_ts = None
    for key in ('lastAttemptAt', 'readAt', 'lastErrorAt'):
        parsed = store_lib.parse_time(repo_entry.get(key))
        if parsed is not None and (last_ts is None or parsed > last_ts):
            last_ts = parsed
    if last_ts is None:
        return True
    return (ref_now - last_ts) >= timedelta(minutes=refresh_minutes)


def refresh_issues(cfg, store=None, now=None, force=False, fetch=None):
    """Refresh stored tracker issues for processed repositories and rebuild page.json.

    When `force` is False (automatic runner refresh), reads only repositories whose last attempt
    is older than `cfg['issueRefreshMinutes']` (or never read).
    When `force` is True (`servr travelr issues`), refreshes every configured processed repository
    now and reports status for every processed repository.

    Returns a list of `(repo_name, status)` tuples (`ok`, `failed`, `no token`, `no tracker`).
    A per-repository `TrackerReadError` preserves old stored data, records the error, and continues
    to remaining repositories. Raises `TokenFileError` when a token file exists but fails checks.
    """
    trackers = cfg.get('trackers') or {}
    refresh_minutes = cfg.get('issueRefreshMinutes', DEFAULT_REFRESH_MINUTES)
    token_path = resolve_token_path(cfg)
    folder = records_lib.travelr_dir(store)
    ref_now = now or store_lib.now_utc()
    now_iso = store_lib.iso(ref_now)

    if not force and not trackers:
        return []

    with records_lib.store_lock(folder) as locked:
        processed_repos, refs_by_repo = records_lib.processed_repos_and_issue_refs_unlocked(locked)
        stored = read_issues_store_unlocked(locked)['repos']

    if not processed_repos:
        if force:
            records_lib.write_page(store=folder, now=ref_now)
        return []

    configured_processed = [repo for repo in processed_repos if repo in trackers]
    if not configured_processed:
        if force:
            records_lib.write_page(store=folder, now=ref_now)
            return [(repo, 'no tracker') for repo in processed_repos]
        return []

    due_repos = [
        repo for repo in configured_processed
        if force or _is_repo_due(stored.get(repo), ref_now, refresh_minutes)
    ]
    if not force and not due_repos:
        return []

    # Check token status before making any network request.
    token_status, token_reason = inspect_token_file(token_path)
    if token_status == 'invalid':
        raise TokenFileError(token_reason)
    if token_status == 'missing':
        if force:
            records_lib.write_page(store=folder, now=ref_now)
            return [
                (repo, 'no token' if repo in trackers else 'no tracker')
                for repo in processed_repos
            ]
        if (folder / records_lib.PAGE_FILE).exists():
            records_lib.write_page(store=folder, now=ref_now)
        return []

    results = []
    attempted = False
    for repo in processed_repos:
        if repo not in trackers:
            if force:
                results.append((repo, 'no tracker'))
            continue
        if repo not in due_repos:
            continue
        attempted = True
        api_base = trackers[repo]['api']
        try:
            fetched = fetch_repo_issues(
                repo,
                api_base,
                token_path,
                referenced_numbers=refs_by_repo.get(repo, ()),
                fetch=fetch,
            )
        except TrackerReadError as error:
            _save_repo_error(folder, repo, str(error), now_iso)
            results.append((repo, 'failed'))
            continue
        if fetched is None:
            results.append((repo, 'no token'))
            continue
        _save_repo_success(folder, repo, fetched, now_iso)
        results.append((repo, 'ok'))

    if attempted or force:
        records_lib.write_page(store=folder, now=ref_now)
    return results

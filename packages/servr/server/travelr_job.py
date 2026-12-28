"""Travelr session job builder, secret scrub, queue/outbox/seen store, and remote push.

Builds one session job JSON object for each finished coordinator session in the same repository
and stores it in `<state folder of servr>/travelr/jobs/` (or `outbox/` and pushes over SSH to
`servr --here travelr put -` when `remote` is configured).

Only the harnesses of this edition of the kit (edition.harnesses) make or take a job: the core
edition has only Pi, so a job of Claude Code or agy is refused, also in a job file that names one.

Python 3 standard library only. Reuses the private storage and validation helpers of
`travelr_records.py` and the shared SSH/scanner helpers of `cli_shared.py`.
"""
from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import unicodedata

import artifactr_store as store_lib
import cli_shared
import edition
import travelr_records as records_lib

SCHEMA_VERSION = 1
# The harnesses that have a transcript reader here. The edition decides which of them make or take a job.
HARNESSES = ('claude', 'pi', 'agy')
HARNESS_NAMES = {'claude': 'Claude Code', 'pi': 'Pi', 'agy': 'agy'}
JOB_KEYS = frozenset({
    'schemaVersion', 'sessionKey', 'repo', 'host', 'endedAt',
    'outcome', 'events', 'harness', 'createdAt',
})
EVENT_ALLOWED_KEYS = frozenset({'id', 'type', 'text', 'integration', 'ref', 'href'})

MAX_JOB_BYTES = 256 * 1024
MAX_OUTCOME_CHARS = 1500
MAX_EVENT_TEXT_CHARS = 300
MAX_SCAN_TEXT_CHARS = 20000
MAX_SESSION_ID_CHARS = 200
MAX_EVENTS = 200
MAX_TOTAL_EVENT_CHARS = 32000

FINISHED_AGE_SECONDS = 5 * 60
MAX_SESSION_AGE_SECONDS = 3 * 24 * 60 * 60
MAX_JOBS_PER_RUN = 3
GIT_TIMEOUT = 10

JOBS_DIR = 'jobs'
OUTBOX_DIR = 'outbox'
OUTBOX_REJECTED_DIR = 'rejected'
SEEN_DIR = 'seen'
# Exit code returned by `servr travelr put` when it refuses a job for its content.
REFUSED_EXIT = 4

SESSION_KEY_PART_RE = re.compile(r'^[A-Za-z0-9._-]+$')

GIT_EVENT_TYPES = frozenset({'commit', 'merge', 'push', 'tag'})
TASK_ROLES = frozenset({'worker', 'reviewer', 'researcher', 'scout'})

# Role detection patterns aligned with packages/tenantext/skills/coordinator-skills/skill-doctor/scripts/collect_sessions.py.
PI_ROLE_LINE = re.compile(r'^# Role: (coordinator|worker|reviewer|researcher|scout)[ \t]*$', re.M)
PROMPT_ROLE_FILE = re.compile(
    r'read the file \S*/prompts/[^\s/]+-(coordinator|worker|reviewer|researcher|scout)-\d+\.md[.:,]?\s+it gives your role',
    re.I,
)
SUBAGENT_CONTEXT_RE = re.compile(
    r'FINAL_COMPRESSED_CONTEXT\s+Role:\s*(worker|reviewer|researcher|scout)\b',
    re.I,
)

# Dummies report patterns: a port of the reader `packages/tenantext/extensions/next-prompt/report.ts` (SYNTAX.md
# of the dummies skill). `_S` and `_DOT` are the JavaScript `\S` and `.`, so both readers give the same
# class. Travelr returns no actions, so it needs no warning check.
_S = '[^\t\n\x0b\x0c\r \xa0  -     　﻿]'
_DOT = '[^\n\r  ]'
_TEXT = f'{_S}(?:{_DOT}*{_S})?'
FENCE_OPEN_RE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
COMPACT_REPORT_RE = re.compile(rf'^\*\*REPORT [1-9][0-9]*(?: \((?:[2-9]|[1-9][0-9]+) turns\))?\*\* {_TEXT}\Z')
COMPACT_OUTCOME_RE = re.compile(rf'^\*\*OUTCOME\*\* {_TEXT}\Z')
COMPACT_ITEM_RE = re.compile(
    rf'^- \*\*\[([1-9][0-9]*)\]\*\* (?:Done|Failed|Unverified|Running|Blocked|Proposal|Needs approval|Retired): {_TEXT}\Z')
COMPACT_WARNING_RE = re.compile(rf'^\*\*Warning:\*\* {_TEXT}\Z')
COMPACT_NEXT_RE = re.compile(r'^\*\*Next:\*\*\Z')
COMPACT_ACTION_RE = re.compile(rf'^- \*\*\[([a-z]+)\]\*\* (?:Agent|Owner decides|Owner)(?:, (?:[^:]|(?<=[0-9]):(?=[0-9]))+)?: {_TEXT}\Z')
CONTEXT_RE = re.compile(rf'^ {{4}}- ({_TEXT})\Z')
COMPACT_NONE_RE = re.compile(rf'^\*\*Next:\*\* None\. {_TEXT}\Z')
DETAILED_HEADING_RE = re.compile(rf'^## {_S}')
DETAILED_ACTION_RE = re.compile(rf'^- \*\*\[([A-Z]+)\]\*\* (?:Agent|Owner decides|Owner)(?:, (?:[^:]|(?<=[0-9]):(?=[0-9]))+)?: {_TEXT}\Z')
DETAILED_NONE_RE = re.compile(rf'^None\. {_TEXT}\Z')
DETAILED_ADDED_RE = re.compile(rf'^added: {_S}')
OWNER_ACTION_RE = re.compile(rf'^- \*\*\[([A-Z]+)\]\*\* (?:\*(?:[^:*]|(?<=[0-9]):(?=[0-9]))+:\* )?(?:Decide|Do): {_TEXT}\Z')
AGENT_ACTION_RE = re.compile(
    rf'^- \*\*\[([A-Z]+)\]\*\* (?:\*(?:[^:*]|(?<=[0-9]):(?=[0-9]))+:\* )?(?!\*|(?:Agent|Owner decides|Owner|Decide|Do)[:,]){_TEXT}\Z')
ROW_START_RE = re.compile(r'^- \*\*\[[A-Z]+\]\*\*(?= )')
# A list line that looks like an action row, also with a wrong label or leading spaces: after the last block of
# syntax 2 it makes the report ambiguous.
LATE_ROW_RE = re.compile(r'^[ \t]*[-*+] \*\*\[')
# A JSON escape of a UTF-16 surrogate. Python decodes a lone one to a character that UTF-8 cannot hold.
SURROGATE_ESCAPE_RE = re.compile(r'\\u[dD][89a-fA-F]')
EMPTY_RE = re.compile(r'^ *\Z')
DETAILED_NEXT, OWNER_HEADING, AGENT_HEADING, RULE_LINE = '## Next', '## Owner', '## Agent', '---'

# System/hook wrappers stripped from user messages before counting them as human-typed owner text.
WRAPPER_TAG_RE = re.compile(
    r'<(system-reminder|openviking-context|environment_context|local-command-caveat|'
    r'local-command-stdout|command-name|command-message|command-args)[^>]*>.*?</\1>',
    re.DOTALL | re.I,
)
AGY_REQUEST_RE = re.compile(
    r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>',
    re.DOTALL,
)
AGY_EXIT_CODE_RE = re.compile(r'Command exited with code ([1-9][0-9]*)\.')
CHECK_CMD_RE = re.compile(r'(?:check\.py|\bnpm\s+test\b|\bunittest\b|\bpytest\b)')
PYTHON_EXE_RE = re.compile(r'^(?:.*/)?python(?:\d+(?:\.\d+)*)?$')
REFLOG_DATE_RE = re.compile(r'@\{([^}]+)\}')

# ---------------------------------------------------------------------------
# Fallback credential detector copied from
# packages/tenantext/skills/coordinator-skills/dummies/scripts/page.py
# (the part "the first guard against a credential" and the function credential).
# ---------------------------------------------------------------------------
_PASSWORD_WORDS = frozenset(('pass' + 'word', 'passwd', 'passphrase'))
_KEY_WORDS = frozenset(('secret', 'tok' + 'en', 'bear' + 'er', 'apikey'))
_ASSIGNMENT = re.compile(
    r'(?:(?<![A-Za-z0-9_])(?P<export>export)[ \t]+)?'
    r'(?<![A-Za-z0-9])(?P<quote>["\']?)(?P<name>[A-Za-z][A-Za-z0-9_-]*)(?P=quote)[ \t]*[:=][ \t"\'`*]*'
    r'(?P<value>[^\s"\'`]+)'
)
_NAME_PARTS = re.compile(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')
_COMMIT = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z', re.IGNORECASE)
_VARIABLE_NAME = re.compile(r'[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\Z')
_EXTENSION = re.compile(r'\.[A-Za-z0-9]{1,8}\Z')
_BLOB = re.compile(r'(?=.*[A-Z])(?=.*[a-z])(?=.*[0-9])[A-Za-z0-9+/=_-]{20,}\Z')
_KEY_TEXT = re.compile(r'[A-Za-z0-9_.~/+=:@%-]+\Z')


def _name_words(name):
    return [word.lower() for word in re.split(r'[_-]+', _NAME_PARTS.sub('_', name)) if word]


def _plain_value(value):
    if value[:1] in '$<{[(%*' or _VARIABLE_NAME.match(value) or '://' in value:
        return True
    return '/' in value and not {'+', '='} & set(value) and (value == value.lower() or bool(_EXTENSION.search(value)))


def _named_value(line):
    for match in _ASSIGNMENT.finditer(line):
        parts = [word for word in _name_words(match['name']) if not word.isdigit()]
        if parts == ['key'] and re.search(r'(?i)(?<![A-Za-z0-9])api[ \t]+\Z', line[:match.start('name')]):
            parts = ['api', 'key']
        words = set(parts)
        value = match['value'].rstrip('.,;:!?)]}>|')
        if _plain_value(value) or not (re.search('[A-Za-z]', value) and re.search('[0-9]', value)):
            continue
        if _PASSWORD_WORDS & words:
            found = len(value) >= 4
        elif _KEY_WORDS & words or (len(parts) > 1 and parts[-1] == 'key'):
            setting = len(parts) > 1 or match['quote'] or match['export']
            found = bool(_KEY_TEXT.match(value)) and (
                len(value) >= 8 if setting else len(value) >= 16 and not _COMMIT.match(value))
        else:
            found = bool(match['export']) and bool(_BLOB.match(value))
        if found:
            return True
    return False


CREDENTIALS = (
    ('private key', re.compile('-----BEGIN [A-Z ]*' + 'PRIVATE ' + 'KEY-----').search),
    ('named value', _named_value),
    ('URL with a password', re.compile(r'://[^/\s:@]+:(?![<$*{\[%])[^/\s@]{4,}@').search),
    ('JSON Web Token', re.compile(r'(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}').search),
    ('authorization header',
     re.compile(r'(?i)authorization:\s*(?:basic|bear' + r'er)\s+[A-Za-z0-9._~+/=-]{8,}').search),
    ('token form', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}'
                              r'|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|hvs\.[A-Za-z0-9_-]{20,})').search),
)


def credential(text):
    """(line number, kind) of the first line that looks like a credential, or None."""
    for number, line in enumerate(str(text).split('\n'), 1):
        for kind, found in CREDENTIALS:
            if found(line):
                return number, kind
    return None


# ---------------------------------------------------------------------------
# Basic text, naming, host and private directory helpers
# ---------------------------------------------------------------------------
def short_hostname():
    raw = socket.gethostname().split('.', 1)[0]
    cleaned = re.sub(r'[^A-Za-z0-9._-]', '', raw)[:63]
    return cleaned or 'host'


def job_name(session_key):
    """Safe file stem made from a sessionKey: slug plus 12-char SHA-256 hex digest."""
    slug = re.sub(r'[^a-z0-9]+', '-', str(session_key).lower()).strip('-')[:48] or 'session'
    digest = hashlib.sha256(str(session_key).encode('utf-8')).hexdigest()[:12]
    return f'{slug}-{digest}'


def _has_control_or_break(text):
    for ch in text:
        if ch in records_lib.LINE_BREAK_CHARS or ord(ch) < 32 or ord(ch) == 127:
            return True
    return False


def one_line(text, limit=MAX_EVENT_TEXT_CHARS):
    """Collapse line breaks and control characters to single spaces and cut to limit when set."""
    replaced = re.sub(r'[\x00-\x1f\x7f\x85\u2028\u2029]+', ' ', str(text))
    collapsed = re.sub(r'[ \t]+', ' ', replaced).strip()
    return collapsed if limit is None else collapsed[:limit]


def _scan_one_line(text):
    """Collapse `text` to one line for secret scanning, or return None if empty or over MAX_SCAN_TEXT_CHARS."""
    line = one_line(text, limit=None)
    if not line or len(line) > MAX_SCAN_TEXT_CHARS:
        return None
    return line


def _valid_session_key_part(part):
    """True when `part` is a safe path-free segment (`[A-Za-z0-9._-]+`, not `.`, no `..`)."""
    return bool(
        isinstance(part, str)
        and part
        and SESSION_KEY_PART_RE.match(part)
        and part != '.'
        and '..' not in part
    )


def _normalize_session_id(raw_id):
    """Keep valid harness session ids unchanged; hash/slug unusual stems so generated jobs always validate."""
    text = str(raw_id or '').strip()
    if _valid_session_key_part(text) and len(text) <= MAX_SESSION_ID_CHARS:
        return text
    slug = re.sub(r'[^A-Za-z0-9_-]+', '-', text).strip('-')[:64] or 'session'
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]
    return f'{slug}-{digest}'


def _file_identity(path):
    """Return `(st_dev, st_ino, st_mtime_ns, st_size)` from `os.lstat(path)`, or None if missing."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _ensure_subdir(base, name):
    """Ensure `<base>/<name>` exists as a private 0700 directory; refuse symlinks on base or subdir."""
    base = records_lib._ensure_private_dir(base)
    sub = base / name
    records_lib._refuse_symlink(sub)
    if sub.exists() and not sub.is_dir():
        raise records_lib.StoreError(f'{sub}: store subdirectory must be a directory')
    sub.mkdir(mode=0o700, exist_ok=True)
    os.chmod(sub, 0o700)
    return sub


def _check_existing_dir(base, name):
    """Return `<base>/<name>` if it exists, refusing symlinks and non-directories; None if absent."""
    base = Path(base)
    records_lib._refuse_symlink(base)
    if not base.exists():
        return None
    if not base.is_dir():
        raise records_lib.StoreError(f'{base}: store path must be a directory')
    sub = base / name
    records_lib._refuse_symlink(sub)
    if not sub.exists():
        return None
    if not sub.is_dir():
        raise records_lib.StoreError(f'{sub}: store subdirectory must be a directory')
    return sub


def _is_seen(store_dir, name):
    seen_dir = _check_existing_dir(store_dir, SEEN_DIR)
    if seen_dir is None:
        return False
    marker = seen_dir / name
    records_lib._refuse_symlink(marker)
    return marker.is_file()


def _mark_seen(store_dir, name):
    seen_dir = _ensure_subdir(store_dir, SEEN_DIR)
    records_lib._write_atomic(seen_dir / name, '')


# ---------------------------------------------------------------------------
# Session job schema validation, queue put, and queue listing
# ---------------------------------------------------------------------------
def check_edition(harness, field='harness'):
    """Refuse a known harness that this edition of the kit leaves out, with a plain message."""
    kept = edition.harnesses()
    if harness in HARNESSES and harness not in kept:
        raise records_lib.JobError(
            f'{field}: {HARNESS_NAMES[harness]} is not in this edition of the kit. Travelr makes and takes jobs '
            f'only for: {", ".join(HARNESS_NAMES[one] for one in kept)}.')


def validate_session_job(job):
    """Validate one session job JSON object. Raises records_lib.JobError on any violation."""
    if not isinstance(job, dict):
        raise records_lib.JobError('job: must be a JSON object')
    keys = set(job.keys())
    missing = sorted(JOB_KEYS - keys)
    extra = sorted(keys - JOB_KEYS)
    if missing:
        raise records_lib.JobError(f'job: missing keys: {", ".join(missing)}')
    if extra:
        raise records_lib.JobError(f'job: unexpected keys: {", ".join(extra)}')

    if type(job['schemaVersion']) is not int or job['schemaVersion'] != SCHEMA_VERSION:
        raise records_lib.JobError(f'job.schemaVersion: must be integer {SCHEMA_VERSION}')
    if not isinstance(job['harness'], str) or job['harness'] not in HARNESSES:
        raise records_lib.JobError(f'job.harness: must be one of {", ".join(HARNESSES)}')
    check_edition(job['harness'], 'job.harness')
    for field in ('sessionKey', 'repo', 'host'):
        value = job[field]
        if not isinstance(value, str) or not value.strip() or len(value) > MAX_EVENT_TEXT_CHARS:
            raise records_lib.JobError(f'job.{field}: must be a non-empty string up to {MAX_EVENT_TEXT_CHARS} chars')
        if _has_control_or_break(value):
            raise records_lib.JobError(f'job.{field}: must be a single line with no control characters')
    key_parts = job['sessionKey'].split(':')
    if len(key_parts) != 3:
        raise records_lib.JobError('job.sessionKey: must have the form <host>:<harness>:<id>')
    key_host, key_harness, key_id = key_parts
    if not _valid_session_key_part(key_host) or not _valid_session_key_part(key_id):
        raise records_lib.JobError(
            'job.sessionKey: host and id parts must match [A-Za-z0-9._-]+ with no "." or ".."')
    if key_harness not in HARNESSES:
        raise records_lib.JobError(f'job.sessionKey: harness part must be one of {", ".join(HARNESSES)}')
    if key_host != job['host']:
        raise records_lib.JobError('job.sessionKey: host part must equal job.host')
    if key_harness != job['harness']:
        raise records_lib.JobError('job.sessionKey: harness part must equal job.harness')
    for field in ('endedAt', 'createdAt'):
        value = job[field]
        if not isinstance(value, str) or store_lib.parse_time(value) is None:
            raise records_lib.JobError(f'job.{field}: must be an ISO 8601 timestamp with timezone')

    outcome = job['outcome']
    if outcome is not None:
        if not isinstance(outcome, str):
            raise records_lib.JobError('job.outcome: must be a string or null')
        if len(outcome) > MAX_OUTCOME_CHARS:
            raise records_lib.JobError(f'job.outcome: must be at most {MAX_OUTCOME_CHARS} characters')

    events = job['events']
    if not isinstance(events, list):
        raise records_lib.JobError('job.events: must be a list')
    if len(events) > MAX_EVENTS:
        raise records_lib.JobError(f'job.events: at most {MAX_EVENTS} events allowed (got {len(events)})')

    # Align event rules directly with travelr_records.validate_job.
    records_lib.validate_job({
        **job,
        'workstreams': [],
        'initiatives': [],
        'openIssues': [],
    })

    total_chars = 0
    for index, event in enumerate(events):
        extra_ev = sorted(set(event.keys()) - EVENT_ALLOWED_KEYS)
        if extra_ev:
            raise records_lib.JobError(f'job.events[{index}]: unexpected keys: {", ".join(extra_ev)}')
        if event['type'] != 'merge' and 'integration' in event:
            raise records_lib.JobError(f'job.events[{index}].integration: allowed only on merge events')
        text = event['text']
        if len(text) > MAX_EVENT_TEXT_CHARS:
            raise records_lib.JobError(
                f'job.events[{index}].text: must be at most {MAX_EVENT_TEXT_CHARS} characters (got {len(text)})')
        if _has_control_or_break(text):
            raise records_lib.JobError(f'job.events[{index}].text: must be one line with no control characters')
        total_chars += len(text)

    if total_chars > MAX_TOTAL_EVENT_CHARS:
        raise records_lib.JobError(
            f'job.events: total text length {total_chars} exceeds {MAX_TOTAL_EVENT_CHARS} characters')
    return job


def _session_is_known(store_dir, session_key):
    """True if session_key already has a queued job, an accepted record, or a failed entry."""
    jobs_dir = _check_existing_dir(store_dir, JOBS_DIR)
    if jobs_dir is not None:
        direct = jobs_dir / f'{job_name(session_key)}.json'
        records_lib._refuse_symlink(direct)
        if direct.is_file():
            return True
        for path in sorted(jobs_dir.glob('*.json')):
            if path.name.startswith('.'):
                continue
            raw = records_lib._read_text(path)
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get('sessionKey') == session_key:
                return True

    for filename in (records_lib.RECORDS_FILE, records_lib.FAILED_FILE):
        for entry in records_lib._read_jsonl(store_dir / filename):
            if entry.get('sessionKey') == session_key:
                return True
    return False


def parse_job_bytes(raw_bytes):
    """Decode, size-check, JSON-parse and validate raw job bytes."""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise records_lib.JobError('job: input must be bytes')
    if len(raw_bytes) > MAX_JOB_BYTES:
        raise records_lib.JobError(f'job: payload {len(raw_bytes)} bytes exceeds {MAX_JOB_BYTES} byte limit')
    try:
        text = raw_bytes.decode('utf-8')
    except UnicodeDecodeError as error:
        raise records_lib.JobError(f'job: invalid UTF-8 ({error})') from None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise records_lib.JobError(f'job: invalid JSON ({error})') from None
    return validate_session_job(data)


def put_job(raw_bytes, store=None):
    """Validate and enqueue one job into `<travelr_dir>/jobs/`.

    Returns ('stored', job) when newly queued or ('known', job) when sessionKey already exists in
    jobs/, records.jsonl, or failed.jsonl. Raises JobError on invalid input (writing nothing) or
    StoreError / StoreLockError on store errors.
    """
    job = parse_job_bytes(raw_bytes)
    folder = records_lib.travelr_dir(store)
    with records_lib.store_lock(folder):
        jobs_dir = _ensure_subdir(folder, JOBS_DIR)
        if _session_is_known(folder, job['sessionKey']):
            return 'known', job
        target = jobs_dir / f'{job_name(job["sessionKey"])}.json'
        payload = json.dumps(job, ensure_ascii=False, indent=2) + '\n'
        records_lib._write_atomic(target, payload)
        return 'stored', job


def list_jobs(store=None):
    """Return queued jobs sorted by (endedAt, createdAt, sessionKey)."""
    folder = records_lib.travelr_dir(store)
    jobs_dir = _check_existing_dir(folder, JOBS_DIR)
    if jobs_dir is None:
        return []
    found = []
    for path in sorted(jobs_dir.glob('*.json')):
        if path.name.startswith('.'):
            continue
        raw = records_lib._read_text(path)
        if raw is None:
            continue
        try:
            data = json.loads(raw)
        except ValueError as error:
            raise records_lib.StoreError(f'{path}: invalid JSON ({error})') from None
        if not isinstance(data, dict) or not isinstance(data.get('sessionKey'), str):
            raise records_lib.StoreError(f'{path}: invalid queued job')
        found.append({
            'sessionKey': data['sessionKey'],
            'endedAt': str(data.get('endedAt') or ''),
            'createdAt': str(data.get('createdAt') or ''),
            'repo': str(data.get('repo') or ''),
            'path': str(path),
        })
    found.sort(key=lambda item: (item['endedAt'], item['createdAt'], item['sessionKey']))
    return found


# ---------------------------------------------------------------------------
# Repository resolution and git trace events
# ---------------------------------------------------------------------------
def _git_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_TERMINAL_PROMPT'] = '0'
    return env


def _run_git(cwd, args, timeout=GIT_TIMEOUT):
    try:
        return subprocess.run(
            ['git', *args],
            cwd=str(cwd),
            env=_git_env(),
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def resolve_repo(cwd):
    """Resolve `cwd` to (main_root, repo_name, has_git, worktree_paths).

    Copied rule from packages/tenantext/skills/coordinator-skills/dummies/scripts/dummies_lib.py
    (main_checkout): a worktree resolves to its main checkout via `git rev-parse --git-common-dir`.
    """
    raw_cwd = str(cwd or os.getcwd())
    abs_cwd = os.path.realpath(raw_cwd) if os.path.exists(raw_cwd) else os.path.abspath(raw_cwd)
    main_root = abs_cwd
    has_git = False
    worktrees = [abs_cwd]

    if os.path.isdir(abs_cwd):
        done = _run_git(abs_cwd, ['rev-parse', '--git-common-dir'])
        if done is not None and done.returncode == 0 and done.stdout.strip():
            has_git = True
            common = os.path.realpath(os.path.join(abs_cwd, done.stdout.strip()))
            if os.path.basename(common) == '.git':
                main_root = os.path.dirname(common)
            else:
                top = _run_git(abs_cwd, ['rev-parse', '--show-toplevel'])
                if top is not None and top.returncode == 0 and top.stdout.strip():
                    main_root = os.path.realpath(top.stdout.strip())
            wt = _run_git(main_root, ['worktree', 'list', '--porcelain'])
            if wt is not None and wt.returncode == 0:
                for line in wt.stdout.splitlines():
                    if line.startswith('worktree '):
                        path = line[len('worktree '):].strip()
                        if path:
                            real = os.path.realpath(path) if os.path.exists(path) else os.path.abspath(path)
                            if real not in worktrees:
                                worktrees.append(real)
    if main_root not in worktrees:
        worktrees.insert(0, main_root)

    base_name = os.path.basename(main_root.rstrip(os.sep)) or 'repo'
    repo_name = one_line(base_name, MAX_EVENT_TEXT_CHARS) or 'repo'
    return main_root, repo_name, has_git, worktrees


def _git_integration_first_parents(main_root):
    """Set of commit hashes on the first-parent line of the integration branch."""
    cfg = _run_git(main_root, ['config', '--get', 'kit.integration'])
    branch = cfg.stdout.strip() if (cfg is not None and cfg.returncode == 0 and cfg.stdout.strip()) else 'main'
    done = _run_git(main_root, ['rev-list', '--first-parent', '-n', '5000', branch])
    if done is None or done.returncode != 0:
        return set()
    return {line.strip() for line in done.stdout.splitlines() if line.strip()}


def collect_git_events(main_root, first_dt, last_dt):
    """Collect commit, merge, push, and tag events in `[first_dt, last_dt]` from `main_root`.

    Returns a list of `(timestamp_dt, event_dict)` pairs. No error when git is absent or fails.
    """
    if not main_root or not os.path.isdir(main_root) or first_dt is None or last_dt is None:
        return []
    if first_dt > last_dt:
        first_dt, last_dt = last_dt, first_dt

    since_arg = store_lib.iso(first_dt - timedelta(seconds=60))
    until_arg = store_lib.iso(last_dt + timedelta(seconds=60))
    results = []

    # Commits (non-merge) across all branches and worktrees.
    commits = _run_git(
        main_root,
        ['log', '--all', '--no-merges', '--format=%H%x1f%h%x1f%cI%x1f%s',
         f'--since={since_arg}', f'--until={until_arg}'],
    )
    if commits is not None and commits.returncode == 0:
        for line in commits.stdout.splitlines():
            parts = line.split('\x1f')
            if len(parts) < 4:
                continue
            _full, short_hash, ciso, subject = parts[0], parts[1], parts[2], parts[3]
            dt = store_lib.parse_time(ciso)
            if dt is None or not (first_dt <= dt <= last_dt):
                continue
            text = _scan_one_line(subject or short_hash)
            if text is not None:
                results.append((dt, {
                    'type': 'commit',
                    'ref': one_line(short_hash, 40),
                    'text': text,
                }))

    # Merge commits across all branches and worktrees.
    merges = _run_git(
        main_root,
        ['log', '--all', '--merges', '--format=%H%x1f%h%x1f%cI%x1f%s',
         f'--since={since_arg}', f'--until={until_arg}'],
    )
    if merges is not None and merges.returncode == 0:
        merge_lines = [line.split('\x1f') for line in merges.stdout.splitlines() if '\x1f' in line]
        first_parents = _git_integration_first_parents(main_root) if merge_lines else set()
        for parts in merge_lines:
            if len(parts) < 4:
                continue
            full_hash, short_hash, ciso, subject = parts[0], parts[1], parts[2], parts[3]
            dt = store_lib.parse_time(ciso)
            if dt is None or not (first_dt <= dt <= last_dt):
                continue
            text = _scan_one_line(subject or f'merge {short_hash}')
            if text is not None:
                results.append((dt, {
                    'type': 'merge',
                    'ref': one_line(short_hash, 40),
                    'text': text,
                    'integration': full_hash in first_parents,
                }))

    # Tags whose creator date is in [first_dt, last_dt].
    tags_by_target = {}
    tags = _run_git(
        main_root,
        ['for-each-ref',
         '--format=%(refname:short)%1f%(objectname)%1f%(*objectname)%1f%(creatordate:iso-strict)%1f%(subject)',
         'refs/tags/'],
    )
    if tags is not None and tags.returncode == 0:
        for line in tags.stdout.splitlines():
            parts = line.split('\x1f')
            if len(parts) < 5:
                continue
            tag_name, obj_hash, peeled_hash, ciso, subject = parts[0], parts[1], parts[2], parts[3], parts[4]
            dt = store_lib.parse_time(ciso)
            if dt is None or not (first_dt <= dt <= last_dt):
                continue
            target_hash = peeled_hash or obj_hash
            if target_hash:
                tags_by_target.setdefault(target_hash, []).append(tag_name)
            raw_text = f'{tag_name}: {subject}' if subject.strip() else tag_name
            text = _scan_one_line(raw_text)
            if text is not None:
                results.append((dt, {
                    'type': 'tag',
                    'ref': one_line(tag_name, 80),
                    'text': text,
                }))

    # Pushes recorded in reflogs of remote-tracking branches (refs/remotes/...).
    remotes = _run_git(main_root, ['for-each-ref', '--format=%(refname)', 'refs/remotes/'])
    if remotes is not None and remotes.returncode == 0:
        for refname in remotes.stdout.splitlines():
            refname = refname.strip()
            if not refname or refname.endswith('/HEAD'):
                continue
            reflog = _run_git(
                main_root,
                ['reflog', 'show', '--date=iso-strict', '--format=%H%x1f%gd%x1f%gs', refname],
            )
            if reflog is None or reflog.returncode != 0:
                continue
            branch = refname[len('refs/remotes/'):] if refname.startswith('refs/remotes/') else refname
            for line in reflog.stdout.splitlines():
                parts = line.split('\x1f')
                if len(parts) < 3:
                    continue
                commit_hash, gd, gs = parts[0], parts[1], parts[2]
                if 'push' not in gs.lower():
                    continue
                match = REFLOG_DATE_RE.search(gd)
                if not match:
                    continue
                dt = store_lib.parse_time(match.group(1))
                if dt is None or not (first_dt <= dt <= last_dt):
                    continue
                tagged = tags_by_target.get(commit_hash)
                if tagged:
                    raw_text = f'push {branch} (tag {", ".join(tagged)})'
                elif 'tag' in gs.lower():
                    raw_text = f'push {branch}: {gs}'
                else:
                    raw_text = f'push {branch}'
                text = _scan_one_line(raw_text)
                if text is not None:
                    results.append((dt, {'type': 'push', 'text': text}))

    return results


# ---------------------------------------------------------------------------
# Dummies report, spawn command, and text helpers
# ---------------------------------------------------------------------------
def _readable_lines(text):
    """The lines outside code fences that are not quotes. A line ends at LF or CRLF only, as the contract says."""
    out = []
    close = None
    for line in re.split(r'\r?\n', str(text)):
        if close is not None:
            if close.match(line):
                close = None
            continue
        fence = FENCE_OPEN_RE.match(line)
        if fence:
            close = re.compile(r'^ {0,3}' + re.escape(fence.group(1)[0]) + '{' + str(len(fence.group(1))) + r',} *\Z')
            continue
        if not line.startswith('>'):
            out.append(line)
    return out


def _hidden(line):
    """True for a control character other than the tab, a format character, U+2028 or U+2029."""
    return any(ch != '\t' and unicodedata.category(ch) in ('Cc', 'Cf', 'Zl', 'Zp') for ch in line)


def _next_label(label, first='A'):
    last = chr(ord(first) + 25)
    for i in range(len(label) - 1, -1, -1):
        if label[i] != last:
            return label[:i] + chr(ord(label[i]) + 1) + first * (len(label) - i - 1)
    return first * (len(label) + 1)


def _below(lines, i):
    """The index of the line below `i`, after at most one empty line."""
    below = i + 1
    if below < len(lines) and EMPTY_RE.match(lines[below]):
        below += 1
    return below


def _headline(lines):
    first = next((i for i, line in enumerate(lines) if not EMPTY_RE.match(line)), None)
    if first is not None and DETAILED_ADDED_RE.match(lines[first]):
        first = next((i for i, line in enumerate(lines) if i > first and not EMPTY_RE.match(line)), None)
    return first


def _is_paragraph(line):
    return line is not None and not line.startswith('#') and not line.startswith(RULE_LINE)


def _block_lines(lines, heading):
    """The lines of the action block below `heading`, and the index after the block."""
    end = _below(lines, heading)
    start = end
    while end < len(lines) and not EMPTY_RE.match(lines[end]):
        end += 1
    return lines[start:end], end


def _detached_context(lines, end):
    while end < len(lines) and EMPTY_RE.match(lines[end]):
        end += 1
    return end < len(lines) and CONTEXT_RE.match(lines[end])


def _classify_detailed2(lines):
    if any(_hidden(line) for line in lines):
        return 'ambiguous'
    sections = [i for i, line in enumerate(lines) if line in (OWNER_HEADING, AGENT_HEADING)]
    names = [lines[i] for i in sections]
    if len(names) > 2 or len(set(names)) != len(names) or (len(names) == 2 and names[0] == AGENT_HEADING):
        return 'ambiguous'
    headings = [i for i, line in enumerate(lines) if DETAILED_HEADING_RE.match(line)]
    if headings[-1] != sections[-1]:
        return 'missing'
    rule = sections[0] - 1
    if rule >= 0 and EMPTY_RE.match(lines[rule]):
        rule -= 1
    if rule < 0 or lines[rule] != RULE_LINE:
        return 'ambiguous'
    if not _is_paragraph(lines[_headline(lines)]):
        return 'ambiguous'
    label, end = 'A', 0
    for n, section in enumerate(sections):
        if n > 0 and any(not EMPTY_RE.match(line) for line in lines[end:section]):
            return 'ambiguous'
        pattern = OWNER_ACTION_RE if lines[section] == OWNER_HEADING else AGENT_ACTION_RE
        block, end = _block_lines(lines, section)
        if not block:
            return 'ambiguous'
        for i, line in enumerate(block):
            if i and CONTEXT_RE.match(line):
                continue
            match = pattern.match(line)
            if not match or match.group(1) != label:
                return 'ambiguous'
            label = _next_label(label)
    if _detached_context(lines, end) or any(LATE_ROW_RE.match(line) for line in lines[end:]):
        return 'ambiguous'
    return 'next'


def _classify_detailed(lines):
    nexts = [i for i, line in enumerate(lines) if line == DETAILED_NEXT]
    syntax2 = any(line in (OWNER_HEADING, AGENT_HEADING) and _below(lines, i) < len(lines)
                  and ROW_START_RE.match(lines[_below(lines, i)]) for i, line in enumerate(lines))
    if syntax2:
        return 'ambiguous' if nexts else _classify_detailed2(lines)
    if not nexts:
        return 'missing'
    if any(_hidden(line) for line in lines) or len(nexts) > 1:
        return 'ambiguous'
    headings = [i for i, line in enumerate(lines) if DETAILED_HEADING_RE.match(line)]
    if headings[-1] != nexts[0]:
        return 'missing'
    if not _is_paragraph(lines[_headline(lines)]):
        return 'ambiguous'
    block, _end = _block_lines(lines, nexts[0])
    if len(block) == 1 and DETAILED_NONE_RE.match(block[0]):
        return 'none'
    label = 'A'
    for line in block:
        match = DETAILED_ACTION_RE.match(line)
        if not match or match.group(1) != label:
            return 'ambiguous'
        label = _next_label(label)
    return 'next' if block else 'ambiguous'


def _has_detailed_block(lines):
    """A detailed action block that competes with a compact report: the rule of `hasDetailedBlock` in report.ts."""
    for i, line in enumerate(lines):
        if line == DETAILED_NEXT:
            test = lambda below: DETAILED_ACTION_RE.match(below) or DETAILED_NONE_RE.match(below)
        elif line in (OWNER_HEADING, AGENT_HEADING):
            test = ROW_START_RE.match
        else:
            continue
        below = _below(lines, i)
        if below < len(lines) and not _hidden(lines[below]) and test(lines[below]):
            return True
    return False


def _classify_compact(lines, head):
    items, actions, label, stage = 0, 0, 'a', 0
    for i in range(head + 1, len(lines)):
        line = lines[i]
        if EMPTY_RE.match(line):
            if stage == 2 and (not actions or _detached_context(lines, i)):
                return 'ambiguous'
            if stage >= 2:
                break
            continue
        if stage == 3:
            return 'ambiguous'
        if actions and CONTEXT_RE.match(line):
            continue
        if COMPACT_NONE_RE.match(line):
            if stage == 2:
                return 'ambiguous'
            stage = 3
        elif (match := COMPACT_ITEM_RE.match(line)):
            if stage > 0 or match.group(1) != str(items + 1):
                return 'ambiguous'
            items += 1
        elif COMPACT_WARNING_RE.match(line):
            if stage > 1:
                return 'ambiguous'
            stage = 1
        elif COMPACT_NEXT_RE.match(line):
            if stage == 2:
                return 'ambiguous'
            stage = 2
        elif stage == 2 and (match := COMPACT_ACTION_RE.match(line)):
            if match.group(1) != label:
                return 'ambiguous'
            actions += 1
            label = _next_label(label, 'a')
        else:
            return 'ambiguous'
    if items == 0:
        return 'ambiguous'
    if stage == 3:
        return 'none'
    if stage < 2:
        return 'missing'
    return 'next' if actions else 'ambiguous'


def classify_dummies_report(text):
    """The class of a message by the rules of `parseReport` in report.ts: missing, ambiguous, none or next."""
    lines = _readable_lines(text)
    heads = [i for i, line in enumerate(lines) if COMPACT_REPORT_RE.match(line) or COMPACT_OUTCOME_RE.match(line)]
    if not heads:
        return _classify_detailed(lines)
    if _has_detailed_block(lines) or len(heads) > 1:
        return 'ambiguous'
    return _classify_compact(lines, heads[0])


def extract_dummies_report(text):
    """If `text` is a dummies report or outcome, return its summary line for a `report` event; else None.

    The class comes from `classify_dummies_report`: a missing or ambiguous report gives None.
    Compact form (`**REPORT <n>...**` or `**OUTCOME**`): returns that line.
    Detailed form: returns its first paragraph (after an optional leading `added:` line).
    """
    if not text or not isinstance(text, str):
        return None
    if classify_dummies_report(text) not in ('none', 'next'):
        return None
    lines = _readable_lines(text)
    for line in lines:
        if COMPACT_REPORT_RE.match(line) or COMPACT_OUTCOME_RE.match(line):
            return _scan_one_line(line)
    paragraph = []
    for line in lines[_headline(lines):]:
        stripped = line.strip()
        if not stripped or stripped.startswith('## ') or stripped.startswith('**Warning:**'):
            break
        paragraph.append(stripped)
    return _scan_one_line(' '.join(paragraph))


def _clean_user_message(text):
    """Strip known system/hook XML wrappers and return human-typed text, or '' if non-human."""
    if not text or not isinstance(text, str):
        return ''
    stripped = text.strip()
    if not stripped:
        return ''
    # Inter-agent Herdr prompts and background task notifications are never owner text.
    if (stripped.startswith('<hc ') or stripped.startswith('<hc>')
            or stripped.startswith('<task-notification')
            or stripped.startswith('<herdr-task-notification')):
        return ''
    cleaned = WRAPPER_TAG_RE.sub('', stripped).strip()
    if not cleaned:
        return ''
    if (cleaned.startswith('<hc ') or cleaned.startswith('<hc>')
            or cleaned.startswith('<task-notification')
            or cleaned.startswith('<herdr-task-notification')):
        return ''
    return cleaned


def _format_pane_event(role, harness, model):
    parts = []
    if harness:
        parts.append(str(harness))
    if model:
        parts.append(f'model {model}')
    label = str(role) if role else 'pane'
    if parts:
        return _scan_one_line(f'spawn {label} ({", ".join(parts)})')
    return _scan_one_line(f'spawn {label}')


def _parse_spawn_command(command):
    """Parse a shell command invoking `spawn.py` and return a formatted `pane` text, or None."""
    if not command or 'spawn.py' not in command:
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    separators = {'&&', '||', ';', '|', '&'}

    segment_start = 0
    for idx, tok in enumerate(tokens):
        if tok in separators:
            segment_start = idx + 1
            continue
        if tok == 'spawn.py' or tok.endswith('/spawn.py'):
            prefix = tokens[segment_start:idx]
            # Ignore searches/reads mentioning spawn.py (e.g. rg/grep/cat/git).
            # Accept direct execution or python/python3 invocation (with optional leading env assignments).
            cmd_prefix = [t for t in prefix if '=' not in t or t.startswith('-')]
            if cmd_prefix:
                if len(cmd_prefix) == 1 and PYTHON_EXE_RE.match(cmd_prefix[0]):
                    pass
                elif len(cmd_prefix) == 2 and PYTHON_EXE_RE.match(cmd_prefix[0]) and cmd_prefix[1].startswith('-'):
                    pass
                else:
                    continue
            role = harness = model = None
            dry_run = False
            j = idx + 1
            while j < len(tokens) and tokens[j] not in separators and tokens[j] != '--':
                arg = tokens[j]
                if arg == '--dry-run':
                    dry_run = True
                elif arg == '--role' and j + 1 < len(tokens):
                    role = tokens[j + 1]
                    j += 1
                elif arg.startswith('--role='):
                    role = arg.split('=', 1)[1]
                elif arg == '--harness' and j + 1 < len(tokens):
                    harness = tokens[j + 1]
                    j += 1
                elif arg.startswith('--harness='):
                    harness = arg.split('=', 1)[1]
                elif arg == '--model' and j + 1 < len(tokens):
                    model = tokens[j + 1]
                    j += 1
                elif arg.startswith('--model='):
                    model = arg.split('=', 1)[1]
                j += 1
            if dry_run:
                continue
            if role or harness:
                return _format_pane_event(role, harness, model)
    return None


def _is_check_command(command):
    return bool(command and CHECK_CMD_RE.search(command))


def _text_from_blocks(content):
    """Extract joined text from a string or a list of content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
                parts.append(block['text'])
        return '\n'.join(parts)
    return ''


def _unwrap_agy_arg(value):
    """agy transcript tool_calls[].args often store JSON-encoded string values; decode when wrapped."""
    if isinstance(value, str) and len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        try:
            decoded = json.loads(value)
            if isinstance(decoded, str):
                return decoded
        except ValueError:
            pass
    return value


def _detect_role_in_text(text):
    if not text:
        return None
    match = PROMPT_ROLE_FILE.search(text)
    if match:
        return match.group(1).lower()
    match = PI_ROLE_LINE.search(text)
    if match:
        return match.group(1).lower()
    return None


def _load_herdr_pane_roles():
    """Map transcript realpaths and session ids from Herdr pane records to (role, session_kind)."""
    state_dir = os.environ.get('HERDR_SKILL_STATE_DIR')
    if not state_dir:
        xdg = os.environ.get('XDG_STATE_HOME')
        base = xdg if (xdg and os.path.isabs(xdg)) else os.path.join(os.path.expanduser('~'), '.local', 'state')
        state_dir = os.path.join(base, 'herdr-skill')
    panes_dir = Path(state_dir) / 'panes'
    by_path = {}
    by_id = {}
    if not panes_dir.is_dir():
        return by_path, by_id
    try:
        entries = list(panes_dir.glob('*.json'))
    except OSError:
        return by_path, by_id
    for path in entries:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        role = str(data.get('role') or '').lower()
        session_kind = str(data.get('session') or '').lower()
        transcript = data.get('transcript')
        if isinstance(transcript, str) and transcript:
            real = os.path.realpath(transcript) if os.path.exists(transcript) else os.path.abspath(transcript)
            by_path[real] = (role, session_kind)
            stem = Path(transcript).stem
            if stem:
                by_id[stem] = (role, session_kind)
            # For agy brain/<convId>/.system_generated/logs/transcript.jsonl, index <convId> too.
            parts = Path(transcript).parts
            if len(parts) >= 4 and parts[-3] == '.system_generated' and parts[-2] == 'logs':
                by_id[parts[-4]] = (role, session_kind)
    return by_path, by_id


def _pane_is_task(pane_info):
    if not pane_info:
        return False
    role, session_kind = pane_info
    return session_kind == 'subagent' or role in TASK_ROLES


# ---------------------------------------------------------------------------
# Per-harness transcript parsers
# ---------------------------------------------------------------------------
def _parse_ts(value):
    if not isinstance(value, str) or not value:
        return None
    return store_lib.parse_time(value)


def _iter_jsonl_lines(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if SURROGATE_ESCAPE_RE.search(line):
                        # A lone surrogate cannot be written as UTF-8: replace it before the class and the write.
                        obj = json.loads(json.dumps(obj, ensure_ascii=False).encode('utf-8', 'replace').decode('utf-8'))
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except OSError:
        return


def _parse_claude_transcript(path, pane_by_path, pane_by_id):
    real_path = os.path.realpath(path)
    session_id = Path(path).stem
    first_dt = last_dt = None
    role = None
    first_user_checked = False
    user_count = 0
    assistant_count = 0
    last_assistant_text = ''
    events = []
    tool_calls = {}

    # Claude Code may emit multiple assistant entries with the same message.id; buffer per message.id.
    cur_asst_id = None
    cur_asst_dt = None
    cur_asst_parts = []

    def flush_assistant():
        nonlocal assistant_count, last_assistant_text, cur_asst_id, cur_asst_dt, cur_asst_parts, role
        if not cur_asst_parts:
            cur_asst_id = None
            cur_asst_dt = None
            return
        raw_text = '\n'.join(cur_asst_parts)
        full_text = raw_text.strip()
        if full_text:
            assistant_count += 1
            last_assistant_text = raw_text if len(raw_text) <= MAX_SCAN_TEXT_CHARS else ''
            if role is None and 'Marker: SUBAGENT_COMPLETE' in full_text:
                sub = SUBAGENT_CONTEXT_RE.search(full_text)
                if sub:
                    role = sub.group(1).lower()
            # The class reads the text as the draft reader does: untrimmed.
            summary = extract_dummies_report(raw_text)
            if summary:
                events.append((cur_asst_dt, {'type': 'report', 'text': summary}))
        cur_asst_id = None
        cur_asst_dt = None
        cur_asst_parts = []

    for obj in _iter_jsonl_lines(path):
        if obj.get('sessionId') and isinstance(obj['sessionId'], str):
            session_id = obj['sessionId']
        dt = _parse_ts(obj.get('timestamp'))
        if dt is not None:
            if first_dt is None or dt < first_dt:
                first_dt = dt
            if last_dt is None or dt > last_dt:
                last_dt = dt

        if obj.get('isSidechain') is True:
            role = 'subagent'

        etype = obj.get('type')
        msg = obj.get('message')
        if not isinstance(msg, dict):
            continue

        if etype == 'user' and msg.get('role') == 'user':
            flush_assistant()
            content = msg.get('content')
            # Process tool results first (no output enters any event).
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get('type') == 'tool_result':
                        if block.get('is_error') is True:
                            cmd = tool_calls.get(block.get('tool_use_id'))
                            if _is_check_command(cmd):
                                cmd_text = _scan_one_line(cmd)
                                if cmd_text:
                                    events.append((dt, {'type': 'check-failed', 'text': cmd_text}))
            if obj.get('isMeta') is True or obj.get('sourceToolUseID'):
                continue
            raw_text = _text_from_blocks(content)
            if raw_text.strip() and not first_user_checked:
                first_user_checked = True
                detected = _detect_role_in_text(raw_text)
                if detected and role is None:
                    role = detected
            cleaned = _clean_user_message(raw_text)
            if cleaned:
                user_count += 1
                owner_text = _scan_one_line(cleaned)
                if owner_text is not None:
                    events.append((dt, {'type': 'owner', 'text': owner_text}))

        elif etype == 'assistant' and msg.get('role') == 'assistant':
            msg_id = msg.get('id')
            if cur_asst_id is not None and msg_id != cur_asst_id:
                flush_assistant()
            content = msg.get('content')
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get('type')
                    if btype == 'text' and isinstance(block.get('text'), str) and block['text'].strip():
                        if cur_asst_dt is None:
                            cur_asst_dt = dt
                        cur_asst_id = msg_id
                        cur_asst_parts.append(block['text'])
                    elif btype == 'tool_use':
                        tname = str(block.get('name') or '')
                        tid = block.get('id')
                        tinput = block.get('input') if isinstance(block.get('input'), dict) else {}
                        if tname in ('Bash', 'bash'):
                            cmd = str(tinput.get('command') or '')
                            if tid:
                                tool_calls[tid] = cmd
                            pane_text = _parse_spawn_command(cmd)
                            if pane_text:
                                events.append((dt, {'type': 'pane', 'text': pane_text}))
                        elif tname == 'herdr_spawn' or tname.endswith('herdr_spawn'):
                            pane_text = _format_pane_event(
                                tinput.get('role'), tinput.get('harness'), tinput.get('model'))
                            if pane_text:
                                events.append((dt, {'type': 'pane', 'text': pane_text}))
            elif isinstance(content, str) and content.strip():
                if cur_asst_dt is None:
                    cur_asst_dt = dt
                cur_asst_id = msg_id
                cur_asst_parts.append(content)

    flush_assistant()

    pane_info = pane_by_path.get(real_path) or pane_by_id.get(session_id)
    if _pane_is_task(pane_info):
        role = pane_info[0] or pane_info[1]
    elif role is None and pane_info and pane_info[0]:
        role = pane_info[0]
    role = role or 'coordinator'

    return {
        'session_id': session_id,
        'role': role,
        'first_dt': first_dt,
        'last_dt': last_dt,
        'user_count': user_count,
        'assistant_count': assistant_count,
        'last_assistant_text': last_assistant_text,
        'events': events,
    }


def _parse_pi_transcript(path, pane_by_path, pane_by_id):
    real_path = os.path.realpath(path)
    stem = Path(path).stem
    session_id = stem.rsplit('_', 1)[-1] if '_' in stem else stem
    first_dt = last_dt = None
    role = None
    system_checked = False
    user_count = 0
    assistant_count = 0
    last_assistant_text = ''
    events = []
    tool_calls = {}

    for obj in _iter_jsonl_lines(path):
        dt = _parse_ts(obj.get('timestamp'))
        if dt is not None:
            if first_dt is None or dt < first_dt:
                first_dt = dt
            if last_dt is None or dt > last_dt:
                last_dt = dt

        etype = obj.get('type')
        if etype == 'session':
            if isinstance(obj.get('id'), str) and obj['id'].strip():
                session_id = obj['id'].strip()
            continue

        if etype != 'message':
            continue
        msg = obj.get('message')
        if not isinstance(msg, dict):
            continue
        mrole = msg.get('role')

        if mrole == 'system' and not system_checked:
            system_checked = True
            chunks = []
            sections = msg.get('sections')
            if isinstance(sections, dict):
                addendum = sections.get('addendum')
                if isinstance(addendum, str):
                    chunks.append(addendum)
            content_text = _text_from_blocks(msg.get('content'))
            if content_text:
                chunks.append(content_text)
            detected = _detect_role_in_text('\n'.join(chunks))
            if detected:
                role = detected

        elif mrole == 'user':
            raw_text = _text_from_blocks(msg.get('content'))
            cleaned = _clean_user_message(raw_text)
            if cleaned:
                user_count += 1
                owner_text = _scan_one_line(cleaned)
                if owner_text is not None:
                    events.append((dt, {'type': 'owner', 'text': owner_text}))

        elif mrole == 'assistant':
            content = msg.get('content')
            text_parts = []
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get('type')
                    if btype == 'text' and isinstance(block.get('text'), str):
                        text_parts.append(block['text'])
                    elif btype in ('toolCall', 'tool_use'):
                        tname = str(block.get('name') or '')
                        tid = block.get('id')
                        args = block.get('arguments') if isinstance(block.get('arguments'), dict) else {}
                        if tname in ('bash', 'Bash'):
                            cmd = str(args.get('command') or '')
                            if tid:
                                tool_calls[tid] = cmd
                            pane_text = _parse_spawn_command(cmd)
                            if pane_text:
                                events.append((dt, {'type': 'pane', 'text': pane_text}))
                        elif tname == 'herdr_spawn' or tname.endswith('herdr_spawn'):
                            pane_text = _format_pane_event(
                                args.get('role'), args.get('harness'), args.get('model'))
                            if pane_text:
                                events.append((dt, {'type': 'pane', 'text': pane_text}))
            elif isinstance(content, str) and content.strip():
                text_parts.append(content)
            raw_text = '\n'.join(text_parts)
            if raw_text.strip():
                assistant_count += 1
                last_assistant_text = raw_text if len(raw_text) <= MAX_SCAN_TEXT_CHARS else ''
                summary = extract_dummies_report(raw_text)
                if summary:
                    events.append((dt, {'type': 'report', 'text': summary}))

        elif mrole == 'toolResult':
            tname = str(msg.get('toolName') or '')
            tid = msg.get('toolCallId')
            if msg.get('isError') is True:
                cmd = tool_calls.get(tid)
                if _is_check_command(cmd):
                    cmd_text = _scan_one_line(cmd)
                    if cmd_text:
                        events.append((dt, {'type': 'check-failed', 'text': cmd_text}))
            if tname == 'codemode':
                details = msg.get('details') if isinstance(msg.get('details'), dict) else {}
                nested = []
                if isinstance(details.get('nestedCalls'), dict) and isinstance(details['nestedCalls'].get('calls'), list):
                    nested = details['nestedCalls']['calls']
                elif isinstance(details.get('calls'), list):
                    nested = details['calls']
                for call in nested:
                    if not isinstance(call, dict):
                        continue
                    cname = str(call.get('name') or '')
                    cargs = call.get('arguments') if isinstance(call.get('arguments'), dict) else {}
                    if cname == 'herdr_spawn' or cname.endswith('herdr_spawn'):
                        pane_text = _format_pane_event(
                            cargs.get('role'), cargs.get('harness'), cargs.get('model'))
                        if pane_text:
                            events.append((dt, {'type': 'pane', 'text': pane_text}))
                    elif cname in ('bash', 'Bash'):
                        cmd = str(cargs.get('command') or '')
                        pane_text = _parse_spawn_command(cmd)
                        if pane_text:
                            events.append((dt, {'type': 'pane', 'text': pane_text}))
                        if call.get('status') == 'error' and _is_check_command(cmd):
                            cmd_text = _scan_one_line(cmd)
                            if cmd_text:
                                events.append((dt, {'type': 'check-failed', 'text': cmd_text}))

    pane_info = pane_by_path.get(real_path) or pane_by_id.get(session_id)
    if role is None and _pane_is_task(pane_info):
        role = pane_info[0] or pane_info[1]
    elif role is None and pane_info and pane_info[0]:
        role = pane_info[0]
    role = role or 'coordinator'

    return {
        'session_id': session_id,
        'role': role,
        'first_dt': first_dt,
        'last_dt': last_dt,
        'user_count': user_count,
        'assistant_count': assistant_count,
        'last_assistant_text': last_assistant_text,
        'events': events,
    }


def _agy_session_id_from_path(path):
    p = Path(path)
    parts = p.parts
    if len(parts) >= 4 and parts[-3] == '.system_generated' and parts[-2] == 'logs':
        return parts[-4]
    return p.stem


def _parse_agy_transcript(path, pane_by_path, pane_by_id):
    real_path = os.path.realpath(path)
    session_id = _agy_session_id_from_path(real_path)
    first_dt = last_dt = None
    role = None
    first_user_checked = False
    user_count = 0
    assistant_count = 0
    last_assistant_text = ''
    events = []
    pending_calls = deque()

    for obj in _iter_jsonl_lines(path):
        dt = _parse_ts(obj.get('created_at'))
        if dt is not None:
            if first_dt is None or dt < first_dt:
                first_dt = dt
            if last_dt is None or dt > last_dt:
                last_dt = dt

        etype = obj.get('type')
        if etype == 'USER_INPUT':
            source = obj.get('source')
            if source not in (None, '', 'USER_EXPLICIT'):
                continue
            raw_content = str(obj.get('content') or '')
            match = AGY_REQUEST_RE.search(raw_content)
            raw_text = match.group(1) if match else raw_content
            if raw_text.strip() and not first_user_checked:
                first_user_checked = True
                detected = _detect_role_in_text(raw_text)
                if detected:
                    role = detected
            cleaned = _clean_user_message(raw_text)
            if cleaned:
                user_count += 1
                owner_text = _scan_one_line(cleaned)
                if owner_text is not None:
                    events.append((dt, {'type': 'owner', 'text': owner_text}))

        elif etype == 'PLANNER_RESPONSE':
            content = obj.get('content')
            if isinstance(content, str) and content.strip():
                assistant_count += 1
                full_text = content.strip()
                last_assistant_text = content if len(content) <= MAX_SCAN_TEXT_CHARS else ''
                if role is None and 'Marker: SUBAGENT_COMPLETE' in full_text:
                    sub = SUBAGENT_CONTEXT_RE.search(full_text)
                    if sub:
                        role = sub.group(1).lower()
                summary = extract_dummies_report(content)
                if summary:
                    events.append((dt, {'type': 'report', 'text': summary}))
            calls = obj.get('tool_calls')
            if isinstance(calls, list):
                for call in calls:
                    if not isinstance(call, dict):
                        continue
                    tname = str(call.get('name') or '')
                    raw_args = call.get('args') if isinstance(call.get('args'), dict) else {}
                    args = {k: _unwrap_agy_arg(v) for k, v in raw_args.items()}
                    pending_calls.append((tname, args))
                    if tname == 'run_command':
                        cmd = str(args.get('CommandLine') or '')
                        pane_text = _parse_spawn_command(cmd)
                        if pane_text:
                            events.append((dt, {'type': 'pane', 'text': pane_text}))
                    elif tname == 'herdr_spawn' or tname.endswith('herdr_spawn'):
                        pane_text = _format_pane_event(
                            args.get('role'), args.get('harness'), args.get('model'))
                        if pane_text:
                            events.append((dt, {'type': 'pane', 'text': pane_text}))

        elif etype == 'GENERIC':
            if not pending_calls:
                continue
            tname, args = pending_calls.popleft()
            if tname == 'run_command':
                cmd = str(args.get('CommandLine') or '')
                if _is_check_command(cmd):
                    content = str(obj.get('content') or '')
                    failed = (
                        obj.get('status') == 'ERROR'
                        or bool(obj.get('error'))
                        or bool(AGY_EXIT_CODE_RE.search(content))
                    )
                    if failed:
                        cmd_text = _scan_one_line(cmd)
                        if cmd_text:
                            events.append((dt, {'type': 'check-failed', 'text': cmd_text}))

    pane_info = pane_by_path.get(real_path) or pane_by_id.get(session_id)
    if role is None and _pane_is_task(pane_info):
        role = pane_info[0] or pane_info[1]
    elif role is None and pane_info and pane_info[0]:
        role = pane_info[0]
    role = role or 'coordinator'

    return {
        'session_id': session_id,
        'role': role,
        'first_dt': first_dt,
        'last_dt': last_dt,
        'user_count': user_count,
        'assistant_count': assistant_count,
        'last_assistant_text': last_assistant_text,
        'events': events,
    }


def _parse_transcript(harness, path, pane_by_path, pane_by_id):
    if harness == 'claude':
        return _parse_claude_transcript(path, pane_by_path, pane_by_id)
    if harness == 'pi':
        return _parse_pi_transcript(path, pane_by_path, pane_by_id)
    if harness == 'agy':
        return _parse_agy_transcript(path, pane_by_path, pane_by_id)
    raise records_lib.JobError(f'unsupported harness: {harness}')


# ---------------------------------------------------------------------------
# Event pruning and secret scrubbing
# ---------------------------------------------------------------------------
def _prune_events(events, max_events=MAX_EVENTS, max_total_chars=MAX_TOTAL_EVENT_CHARS):
    """Keep events within `max_events` (when set) and `max_total_chars` (when set).

    Priority kept: every git event, every report, the first 10 owner events, and the newest owner
    events; oldest of the remaining events (pane, check-failed, middle owner) are dropped first.
    """
    total_chars = sum(len(ev['text']) for ev in events) if max_total_chars is not None else 0
    over_count = max_events is not None and len(events) > max_events
    over_chars = max_total_chars is not None and total_chars > max_total_chars
    if not over_count and not over_chars:
        return list(events)

    owner_indices = [i for i, ev in enumerate(events) if ev['type'] == 'owner']
    first_owners = set(owner_indices[:10])
    newest_owners = set(owner_indices[-10:]) if len(owner_indices) > 10 else set()

    # Lower drop_tier is dropped first; within a tier, smaller index (older) is dropped first.
    def drop_key(idx):
        ev = events[idx]
        etype = ev['type']
        if etype in ('pane', 'check-failed'):
            return (0, idx)
        if etype == 'owner':
            if idx not in first_owners and idx not in newest_owners:
                return (1, idx)
            if idx in newest_owners and idx not in first_owners:
                return (2, idx)
            return (3, idx)
        if etype == 'report':
            return (4, idx)
        # Git events (commit, merge, push, tag) have highest retention priority.
        return (5, idx)

    drop_order = sorted(range(len(events)), key=drop_key)
    kept = set(range(len(events)))

    for idx in drop_order:
        count_ok = max_events is None or len(kept) <= max_events
        chars_ok = max_total_chars is None or total_chars <= max_total_chars
        if count_ok and chars_ok:
            break
        kept.remove(idx)
        if max_total_chars is not None:
            total_chars -= len(events[idx]['text'])

    return [events[i] for i in range(len(events)) if i in kept]


def _extract_flagged_files(report, known_names):
    """Extract filenames from scanner output, preferring FAIL lines when present."""
    name_re = re.compile(r'\b(ev-\d{4}\.txt|outcome\.txt)\b')
    fail_hits = set()
    all_hits = set()
    for line in report.splitlines():
        matches = [m for m in name_re.findall(line) if m in known_names]
        if not matches:
            continue
        all_hits.update(matches)
        if line.lstrip().startswith('FAIL'):
            fail_hits.update(matches)
    return fail_hits if fail_hits else all_hits


def _run_kit_scan_files(command, files):
    """Run scanner command once in a new scratch git repo containing `files` (`{name: text}`).

    Returns (status, flagged_names):
      status == 'ok': scanner ran; flagged_names is the set of filenames with findings.
      status == 'unattributed': scanner exited 1 (finding) without naming specific files.
      status == 'error': scanner could not run (exit != 0/1, OSError, timeout).
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_CONFIG_NOSYSTEM'] = '1'
    env['GIT_TERMINAL_PROMPT'] = '0'
    work = tempfile.mkdtemp(prefix='travelr-scan-')
    try:
        names = sorted(files.keys())
        for name in names:
            fd = os.open(os.path.join(work, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as handle:
                handle.write(files[name].encode('utf-8'))
        try:
            subprocess.run(['git', 'init', '-q', work], env=env, check=True, capture_output=True, timeout=60)
            subprocess.run(['git', '-C', work, 'add', '--', *names], env=env, check=True, capture_output=True,
                           timeout=60)
            done = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True,
                                  timeout=cli_shared.SCAN_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return 'error', set()
        if done.returncode == 0:
            return 'ok', set()
        if done.returncode == 1:
            report = (done.stdout or '') + '\n' + (done.stderr or '')
            flagged = _extract_flagged_files(report, set(names))
            if flagged:
                return 'ok', flagged
            return 'unattributed', set()
        return 'error', set()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def scrub_secrets(events, outcome):
    """Drop any event with a credential finding and clear a flagged outcome. Never fails open."""
    # Drop oversized texts that cannot be scanned whole rather than cutting them before the scan.
    scannable_events = [
        ev for ev in events
        if isinstance(ev.get('text'), str) and len(ev['text']) <= MAX_SCAN_TEXT_CHARS
    ]
    if outcome is not None and (not isinstance(outcome, str) or len(outcome) > MAX_SCAN_TEXT_CHARS):
        outcome = None
    if not scannable_events and outcome is None:
        return [], None

    files = {f'ev-{i:04d}.txt': ev['text'] for i, ev in enumerate(scannable_events, 1)}
    if outcome is not None:
        files['outcome.txt'] = outcome

    flagged = set()
    unattributed = False
    regex_ran = False
    scanner_ran = False

    try:
        command = cli_shared.find_scanner(quiet=True)
        if command is not None:
            status, hits = _run_kit_scan_files(command, files)
            if status == 'ok':
                scanner_ran = True
                flagged.update(hits)
            elif status == 'unattributed':
                scanner_ran = True
                unattributed = True

        # Run the local credential regex guard as fallback and second defense.
        for name, text in files.items():
            if credential(text) is not None:
                flagged.add(name)
        regex_ran = True
    except Exception:
        # Fail closed: if neither check ran cleanly, drop all owner events and outcome.
        return [ev for ev in scannable_events if ev['type'] != 'owner'], None

    if not scanner_ran and not regex_ran:
        return [ev for ev in scannable_events if ev['type'] != 'owner'], None

    if unattributed:
        # Scanner reported a finding without identifying which file: fail closed on owner + outcome,
        # and still drop any flagged non-owner event.
        return [
            ev for i, ev in enumerate(scannable_events, 1)
            if ev['type'] != 'owner' and f'ev-{i:04d}.txt' not in flagged
        ], None

    clean_events = [
        ev for i, ev in enumerate(scannable_events, 1)
        if f'ev-{i:04d}.txt' not in flagged
    ]
    clean_outcome = None if 'outcome.txt' in flagged else outcome
    return clean_events, clean_outcome


# ---------------------------------------------------------------------------
# Public digest builder (read-only; writes nothing to the store)
# ---------------------------------------------------------------------------
def digest_transcript(harness, transcript_path, cwd=None, main_root=None, repo=None,
                      host=None, now=None, session_id=None, has_git=None,
                      pane_by_path=None, pane_by_id=None):
    """Parse one finished transcript and return `(status, result)`.

    `status` is one of:
      - `'ok'`: `result` is a validated session job dict.
      - `'skip_role'`: task/subagent session (`result` is `{'sessionKey', 'role', 'sessionId'}`).
      - `'skip_short'`: fewer than 2 human user messages or no assistant message.
    Writes nothing to disk (except temporary scratch scan dirs which are removed).
    """
    if harness not in HARNESSES:
        raise records_lib.JobError(f'unsupported harness: {harness}')
    check_edition(harness)
    if pane_by_path is None or pane_by_id is None:
        pane_by_path, pane_by_id = _load_herdr_pane_roles()

    parsed = _parse_transcript(harness, transcript_path, pane_by_path, pane_by_id)
    sid = _normalize_session_id(session_id or parsed['session_id'])
    short_host = host or short_hostname()
    session_key = f'{short_host}:{harness}:{sid}'

    if parsed['role'] != 'coordinator':
        return 'skip_role', {'sessionKey': session_key, 'role': parsed['role'], 'sessionId': sid}

    if parsed['user_count'] < 2 or parsed['assistant_count'] < 1:
        return 'skip_short', {
            'sessionKey': session_key,
            'userCount': parsed['user_count'],
            'assistantCount': parsed['assistant_count'],
            'sessionId': sid,
        }

    if main_root is None or repo is None or has_git is None:
        resolved_root, resolved_repo, resolved_git, _wts = resolve_repo(cwd or os.getcwd())
        main_root = main_root or resolved_root
        repo = repo or resolved_repo
        if has_git is None:
            has_git = resolved_git

    now_dt = now if isinstance(now, datetime) else store_lib.now_utc()
    try:
        mtime_dt = datetime.fromtimestamp(os.path.getmtime(transcript_path), tz=timezone.utc)
    except OSError:
        mtime_dt = now_dt

    first_dt = parsed['first_dt'] or mtime_dt
    last_dt = parsed['last_dt'] or mtime_dt

    timed_events = list(parsed['events'])
    if has_git:
        timed_events.extend(collect_git_events(main_root, first_dt, last_dt))

    # Stable chronological order: keep transcript order for ties or missing timestamps.
    indexed = []
    fallback_dt = first_dt
    for seq, (dt, ev) in enumerate(timed_events):
        sort_dt = dt if dt is not None else fallback_dt
        if dt is not None:
            fallback_dt = dt
        indexed.append((sort_dt, seq, ev))
    indexed.sort(key=lambda item: (item[0], item[1]))
    ordered = [ev for _dt, _seq, ev in indexed]

    # Outcome: full last assistant text (up to MAX_SCAN_TEXT_CHARS) when it is a dummies
    # report/outcome; cut to MAX_OUTCOME_CHARS only after scrub_secrets passes.
    outcome = None
    raw_last = parsed['last_assistant_text'] or ''
    if raw_last.strip() and len(raw_last) <= MAX_SCAN_TEXT_CHARS and extract_dummies_report(raw_last) is not None:
        outcome = raw_last.strip()

    # Order: prune by count first (so huge sessions do not scan thousands of files), scan full
    # texts, cut passing texts to job limits, then apply the character-sum pruning rule.
    count_pruned = _prune_events(ordered, max_events=MAX_EVENTS, max_total_chars=None)
    clean_events, clean_outcome = scrub_secrets(count_pruned, outcome)

    cut_outcome = clean_outcome[:MAX_OUTCOME_CHARS] if clean_outcome is not None else None
    cut_events = []
    for ev in clean_events:
        cut_ev = dict(ev)
        cut_ev['text'] = one_line(ev['text'], MAX_EVENT_TEXT_CHARS)
        cut_events.append(cut_ev)

    final_events = _prune_events(cut_events, max_events=MAX_EVENTS, max_total_chars=MAX_TOTAL_EVENT_CHARS)

    numbered = []
    for idx, ev in enumerate(final_events, 1):
        entry = {'id': f'E{idx}', 'type': ev['type'], 'text': ev['text']}
        if ev['type'] == 'merge':
            entry['integration'] = bool(ev.get('integration', False))
        if ev.get('ref'):
            entry['ref'] = one_line(ev['ref'], 120)
        numbered.append(entry)

    job = {
        'schemaVersion': SCHEMA_VERSION,
        'sessionKey': session_key,
        'repo': repo,
        'host': short_host,
        'endedAt': store_lib.iso(last_dt),
        'outcome': cut_outcome,
        'events': numbered,
        'harness': harness,
        'createdAt': store_lib.iso(now_dt),
    }
    validate_session_job(job)
    return 'ok', job


# ---------------------------------------------------------------------------
# Candidate transcript discovery per harness
# ---------------------------------------------------------------------------
def _claude_project_dir_name(path):
    return re.sub(r'[/.]', '-', str(path))


def _pi_session_dir_name(cwd):
    """Copied from packages/tenantext/skills/herdr/scripts/_common.py (pi_session_dir_name)."""
    return '--' + re.sub(r'[/\\:]', '-', re.sub(r'^[/\\]', '', str(cwd))) + '--'


def _pi_agent_dirs():
    """Copied from packages/tenantext/skills/herdr/scripts/_common.py (pi_agent_dirs)."""
    home = Path.home()
    candidates = [os.environ.get('PI_CODING_AGENT_DIR'), home / '.pi' / 'agent']
    profiles = home / '.pi' / 'profiles'
    if profiles.is_dir():
        try:
            candidates.extend(sorted(profiles.glob('*')))
        except OSError:
            pass
    out = []
    for item in candidates:
        if not item:
            continue
        p = Path(os.path.expanduser(str(item))).resolve()
        if p not in out and p.is_dir():
            out.append(p)
    return out


def _load_agy_workspaces(agy_root):
    """Map conversationId -> workspace path from `~/.gemini/antigravity-cli/history.jsonl`."""
    mapping = {}
    history = Path(agy_root) / 'history.jsonl'
    if not history.is_file():
        return mapping
    for obj in _iter_jsonl_lines(history):
        cid = obj.get('conversationId')
        ws = obj.get('workspace')
        if isinstance(cid, str) and cid and isinstance(ws, str) and ws:
            mapping[cid] = ws
    return mapping


def _pi_header_session_id(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as handle:
            line = handle.readline().strip()
        if line:
            obj = json.loads(line)
            if isinstance(obj, dict) and obj.get('type') == 'session' and isinstance(obj.get('id'), str):
                return obj['id'].strip()
    except (OSError, ValueError):
        pass
    stem = Path(path).stem
    return stem.rsplit('_', 1)[-1] if '_' in stem else stem


def find_candidate_transcripts(harness, cwd, main_root, has_git, worktrees,
                               current_session=None, current_transcript=None, now_ts=None):
    """Discover finished candidate transcripts for `harness` in the same repository.

    Returns list of `(mtime, path, quick_session_id)` sorted newest mtime first.
    Filters out current session, files younger than 5 minutes, and files older than 3 days.
    """
    now_ts = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    cur_real = os.path.realpath(current_transcript) if current_transcript else None
    repo_paths = list(dict.fromkeys([
        os.path.realpath(cwd) if os.path.exists(cwd) else os.path.abspath(cwd),
        main_root,
        os.path.join(main_root, '.local'),
        *worktrees,
    ]))

    raw_paths = []
    if harness == 'claude':
        folders = []
        if current_transcript:
            parent = Path(current_transcript).parent
            if parent.is_dir():
                folders.append(parent)
        projects_root = Path.home() / '.claude' / 'projects'
        if projects_root.is_dir():
            for p in repo_paths:
                folder = projects_root / _claude_project_dir_name(p)
                if folder.is_dir():
                    folders.append(folder)
        seen_dirs = set()
        for folder in folders:
            real_dir = os.path.realpath(folder)
            if real_dir in seen_dirs:
                continue
            seen_dirs.add(real_dir)
            try:
                for path in folder.glob('*.jsonl'):
                    if path.is_file() and not path.is_symlink():
                        raw_paths.append((path, path.stem))
            except OSError:
                continue

    elif harness == 'pi':
        folders = []
        if current_transcript:
            parent = Path(current_transcript).parent
            if parent.is_dir():
                folders.append(parent)
        wanted_names = {_pi_session_dir_name(p) for p in repo_paths}
        main_prefix = _pi_session_dir_name(main_root)[:-2] + '-'
        for agent_dir in _pi_agent_dirs():
            sessions_root = agent_dir / 'sessions'
            if not sessions_root.is_dir():
                continue
            try:
                children = list(sessions_root.iterdir())
            except OSError:
                continue
            for folder in children:
                if not folder.is_dir():
                    continue
                if folder.name in wanted_names or folder.name.startswith(main_prefix):
                    folders.append(folder)
        seen_dirs = set()
        for folder in folders:
            real_dir = os.path.realpath(folder)
            if real_dir in seen_dirs:
                continue
            seen_dirs.add(real_dir)
            try:
                for path in folder.glob('*.jsonl'):
                    if path.is_file() and not path.is_symlink():
                        raw_paths.append((path, None))
            except OSError:
                continue

    elif harness == 'agy':
        agy_root = Path.home() / '.gemini' / 'antigravity-cli'
        brain_root = agy_root / 'brain'
        if current_transcript:
            p = Path(current_transcript)
            if len(p.parts) >= 4 and p.parts[-3] == '.system_generated' and p.parts[-2] == 'logs':
                alt_brain = p.parents[3]
                if alt_brain.is_dir():
                    brain_root = alt_brain
                    agy_root = alt_brain.parent
        workspaces = _load_agy_workspaces(agy_root)
        repo_cache = {}
        repo_path_set = set(repo_paths)

        def same_repo(ws_path):
            if not ws_path:
                return False
            real_ws = os.path.realpath(ws_path) if os.path.exists(ws_path) else os.path.abspath(ws_path)
            if real_ws in repo_path_set or real_ws.startswith(main_root + os.sep):
                return True
            if not has_git:
                return real_ws == main_root
            if real_ws not in repo_cache:
                ws_root, _r, _g, _w = resolve_repo(real_ws)
                repo_cache[real_ws] = ws_root
            return repo_cache[real_ws] == main_root

        if brain_root.is_dir():
            try:
                conv_dirs = list(brain_root.iterdir())
            except OSError:
                conv_dirs = []
            for conv_dir in conv_dirs:
                if not conv_dir.is_dir():
                    continue
                cid = conv_dir.name
                logs_dir = conv_dir / '.system_generated' / 'logs'
                candidate = logs_dir / 'transcript.jsonl'
                if not candidate.is_file():
                    candidate = logs_dir / 'transcript_full.jsonl'
                if not candidate.is_file() or candidate.is_symlink():
                    continue
                # Check mtime before resolving workspace repo for speed.
                try:
                    mtime = candidate.stat().st_mtime
                except OSError:
                    continue
                age = now_ts - mtime
                if age < FINISHED_AGE_SECONDS or age > MAX_SESSION_AGE_SECONDS:
                    continue
                ws = workspaces.get(cid)
                if same_repo(ws):
                    raw_paths.append((candidate, cid))
    else:
        raise records_lib.JobError(f'unsupported harness: {harness}')

    candidates = []
    seen_real = set()
    for path, quick_sid in raw_paths:
        real = os.path.realpath(path)
        if real in seen_real:
            continue
        seen_real.add(real)
        if cur_real and real == cur_real:
            continue
        try:
            mtime = os.path.getmtime(real)
        except OSError:
            continue
        age = now_ts - mtime
        if age < FINISHED_AGE_SECONDS or age > MAX_SESSION_AGE_SECONDS:
            continue
        raw_sid = quick_sid if quick_sid is not None else (_pi_header_session_id(real) if harness == 'pi' else Path(real).stem)
        sid = _normalize_session_id(raw_sid)
        if current_session and (raw_sid == current_session or sid == _normalize_session_id(current_session)):
            continue
        candidates.append((mtime, real, sid))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates


# ---------------------------------------------------------------------------
# Outbox delivery and main `job` command
# ---------------------------------------------------------------------------
def flush_outbox(store_dir, remote):
    """Send queued outbox files oldest-first via SSH `servr --here travelr put -`.

    Successful sends (exit 0) remove the outbox file only when unchanged during the send.
    Rejected jobs (exit 4) move into `outbox/rejected/` under the same unchanged-file check.
    Other exit codes (including exit 2 from an older CLI) and connection failures keep the file
    for the next session start. A saved job of a harness that this edition leaves out (an outbox of
    an earlier edition) is not sent: it moves into `outbox/rejected/` with the reason in a file
    `<name>.reason.txt` beside it, and counts as rejected.
    """
    outbox_dir = _check_existing_dir(store_dir, OUTBOX_DIR)
    if outbox_dir is None:
        return {'sent': 0, 'failed': 0, 'rejected': 0}

    files = []
    for path in outbox_dir.glob('*.json'):
        if path.name.startswith('.'):
            continue
        records_lib._refuse_symlink(path)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        files.append((mtime, path.name, path))
    files.sort(key=lambda item: (item[0], item[1]))

    sent = 0
    failed = 0
    rejected = 0
    for _mtime, _name, path in files:
        records_lib._refuse_symlink(path)
        before_id = _file_identity(path)
        if before_id is None:
            continue
        raw = records_lib._read_text(path)
        if raw is None:
            continue
        reason = _unsupported_reason(raw)
        if reason is not None:
            rejected += _keep_apart(store_dir, outbox_dir, path, before_id, reason)
            continue
        try:
            done = cli_shared.remote_call(
                remote,
                ['--here', 'travelr', 'put', '-'],
                data=raw.encode('utf-8'),
                program='servr',
                quiet=True,
            )
        except cli_shared.Stop:
            failed += 1
            break
        if done.returncode == 0:
            with records_lib.store_lock(store_dir):
                records_lib._refuse_symlink(path)
                if _file_identity(path) == before_id:
                    try:
                        os.unlink(path)
                    except FileNotFoundError:
                        pass
            sent += 1
        elif done.returncode == REFUSED_EXIT:
            with records_lib.store_lock(store_dir):
                records_lib._refuse_symlink(path)
                if _file_identity(path) == before_id:
                    rejected_dir = _ensure_subdir(outbox_dir, OUTBOX_REJECTED_DIR)
                    target = rejected_dir / path.name
                    records_lib._refuse_symlink(target)
                    try:
                        os.replace(path, target)
                    except FileNotFoundError:
                        pass
                    else:
                        rejected += 1
        else:
            failed += 1
    return {'sent': sent, 'failed': failed, 'rejected': rejected}


def _unsupported_reason(raw):
    """The refusal of check_edition for the harness of a saved job text, or None. A text that is not a job object
    goes to the remote as before: only a harness of the full edition is checked here, before any transport."""
    try:
        job = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    harness = job.get('harness') if isinstance(job, dict) else None
    try:
        check_edition(harness)
    except records_lib.JobError as error:
        return str(error)
    return None


def _keep_apart(store_dir, outbox_dir, path, before_id, reason):
    """Move an outbox file into `outbox/rejected/` with its reason file, when unchanged since read: 1 when moved."""
    with records_lib.store_lock(store_dir):
        records_lib._refuse_symlink(path)
        if _file_identity(path) != before_id:
            return 0
        rejected_dir = _ensure_subdir(outbox_dir, OUTBOX_REJECTED_DIR)
        target = rejected_dir / path.name
        records_lib._refuse_symlink(target)
        note = rejected_dir / f'{path.stem}.reason.txt'
        records_lib._refuse_symlink(note)
        records_lib._write_atomic(note, f'Not sent: {reason}\n')
        try:
            os.replace(path, target)
        except FileNotFoundError:
            return 0
        return 1


def run_job(harness, cwd, session=None, transcript=None, here=False, store=None, now=None):
    """Find finished coordinator sessions in the same repo, build up to 3 jobs, and store or send them."""
    if harness not in HARNESSES:
        raise records_lib.JobError(f'unsupported harness: {harness}')
    # The session list of a harness outside the edition is not read.
    check_edition(harness)

    remote = None if here else cli_shared.remote_of(cli_shared.config())
    store_dir = records_lib.travelr_dir(store)
    now_dt = now if isinstance(now, datetime) else store_lib.now_utc()
    now_ts = now_dt.timestamp()
    short_host = short_hostname()

    main_root, repo_name, has_git, worktrees = resolve_repo(cwd)
    candidates = find_candidate_transcripts(
        harness, cwd, main_root, has_git, worktrees,
        current_session=session, current_transcript=transcript, now_ts=now_ts,
    )
    pane_by_path, pane_by_id = _load_herdr_pane_roles() if candidates else ({}, {})

    created = 0
    queued = 0
    skipped = 0
    for _mtime, path, quick_sid in candidates:
        if created >= MAX_JOBS_PER_RUN:
            break
        quick_key = f'{short_host}:{harness}:{quick_sid}'
        quick_name = job_name(quick_key)
        if _is_seen(store_dir, quick_name):
            continue

        status, result = digest_transcript(
            harness, path,
            cwd=cwd, main_root=main_root, repo=repo_name,
            host=short_host, now=now_dt, has_git=has_git,
            pane_by_path=pane_by_path, pane_by_id=pane_by_id,
        )
        session_key = result['sessionKey']
        name = job_name(session_key)

        if status != 'ok':
            with records_lib.store_lock(store_dir):
                if not _is_seen(store_dir, name):
                    _mark_seen(store_dir, name)
            skipped += 1
            continue

        payload = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
        wrote = False
        with records_lib.store_lock(store_dir):
            if _is_seen(store_dir, name):
                continue
            if remote is None:
                jobs_dir = _ensure_subdir(store_dir, JOBS_DIR)
                if not _session_is_known(store_dir, session_key):
                    records_lib._write_atomic(jobs_dir / f'{name}.json', payload)
                    wrote = True
                _mark_seen(store_dir, name)
            else:
                outbox_dir = _ensure_subdir(store_dir, OUTBOX_DIR)
                records_lib._write_atomic(outbox_dir / f'{name}.json', payload)
                _mark_seen(store_dir, name)
                wrote = True
        if wrote:
            created += 1
            if remote is None:
                queued += 1

    flush_stats = flush_outbox(store_dir, remote) if remote else {'sent': 0, 'failed': 0, 'rejected': 0}
    return {'created': created, 'queued': queued, 'skipped': skipped, **flush_stats}

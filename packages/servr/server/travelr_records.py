#!/usr/bin/env python3
"""The Travelr record store, record check and page-data fold of servr.

All store files live under `<state folder of servr>/travelr/`:
  - `records.jsonl`: append-only accepted session records with code-owned facts
  - `failed.jsonl`: one line per rejected session
  - `initiatives.json`: owner-configured initiatives (seeded from defaults when absent)
  - `issues.json`: cached tracker issues per configured repository
  - `issue-jobs.json`: cached drift check answers, read-only drafts, and daily call counts
  - `page.json`: folded page data consumed by the Travelr web page
  - `lock`: exclusive lock file guarding writers and consistent reads

Python 3 standard library only.
"""
import argparse
from contextlib import contextmanager
from datetime import timedelta, timezone
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
import unicodedata

SERVER_DIR = Path(os.path.realpath(__file__)).parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
import artifactr_store as store_lib  # noqa: E402

RECORD_SCHEMA_VERSION = 1
PAGE_SCHEMA_VERSION = 3
DEFAULT_STALE_ISSUE_DAYS = 14
MAX_JOB_OPEN_ISSUES = 40
STAGE_NOTE_UNPROVEN = 'stage claim not proven'

RECORDS_FILE = 'records.jsonl'
FAILED_FILE = 'failed.jsonl'
INITIATIVES_FILE = 'initiatives.json'
PAGE_FILE = 'page.json'
LOCK_FILE = 'lock'
DEFAULT_INITIATIVES_PATH = SERVER_DIR / 'travelr_initiatives.default.json'

LOCK_TIMEOUT = 10.0
NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
CLOEXEC = getattr(os, 'O_CLOEXEC', 0)

EVENT_TYPES = ('owner', 'report', 'commit', 'merge', 'push', 'tag', 'check-failed', 'pane')
EVENT_SOURCE_KIND = {'commit': 'commit', 'merge': 'merge', 'tag': 'release'}

KINDS = ('work', 'no-change')
STAGES = ('idea', 'planned', 'in progress', 'merged', 'released', 'parked', 'dropped', 'unchanged')
STAGE_ORDER = {'idea': 0, 'planned': 1, 'in progress': 2, 'merged': 3, 'released': 4}

RECORD_KEYS = frozenset({'schemaVersion', 'sessionKey', 'kind', 'outcome', 'workstreams', 'nextStep'})
WORKSTREAM_KEYS = frozenset({
    'ref', 'newTitle', 'newPurpose', 'stage', 'stageEvidence',
    'milestone', 'milestoneEvidence', 'initiative', 'issueLinks',
})
ISSUE_LINK_KEYS = frozenset({'number', 'evidence'})

HTTP_RE = re.compile(r'http', re.IGNORECASE)
TAG_PUSH_RE = re.compile(r'\btags?\b|refs/tags/', re.IGNORECASE)
LINE_BREAK_CHARS = frozenset('\n\r\x85\u2028\u2029')
LINK_EVENT_TYPES = frozenset({'commit', 'merge', 'report'})
HASH_ISSUE_RE = re.compile(r'(?<![^\W_])#([1-9][0-9]{0,6})(?![^\W_])')
WORD_ISSUE_RE = re.compile(r'(?<![^\W_])(?:issue|ticket)[ \t]+([1-9][0-9]{0,6})(?![^\W_])', re.IGNORECASE)


class JobError(ValueError):
    """The job input passed by code is missing a required field or has an invalid value."""


class StoreError(ValueError):
    """A Travelr store file is not valid, is a symlink, or refused an operation."""


class StoreLockError(TimeoutError):
    """The exclusive lock on the Travelr store was not acquired before the timeout."""


# ---------------------------------------------------------------------------
# Store paths, permissions, locking and low-level I/O
# ---------------------------------------------------------------------------
def travelr_dir(store=None):
    """Path of the Travelr store folder: `store` when given, else `<state folder of servr>/travelr`."""
    return Path(store) if store is not None else store_lib.state_dir() / 'travelr'


def _ensure_private_dir(folder):
    """Create `folder` (and its servr state parent if needed) with mode 0700; refuse a symlink."""
    folder = Path(folder)
    if os.path.lexists(folder) and os.path.islink(folder):
        raise StoreError(f'{folder}: store directory must not be a symlink')
    if not folder.parent.exists():
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(folder.parent, 0o700)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    return folder


def _refuse_symlink(path):
    if os.path.lexists(path) and os.path.islink(path):
        raise StoreError(f'{path}: store file must not be a symlink')


@contextmanager
def store_lock(folder, timeout=LOCK_TIMEOUT):
    """Acquire an exclusive lock on `<folder>/lock` (mode 0600)."""
    folder = _ensure_private_dir(folder)
    lock_path = folder / LOCK_FILE
    _refuse_symlink(lock_path)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | NOFOLLOW | CLOEXEC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                if deadline is not None and time.monotonic() >= deadline:
                    raise StoreLockError(f'could not lock {lock_path} within {timeout}s') from None
                time.sleep(0.02)
        try:
            yield folder
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _read_text(path):
    """Read a regular private store file without following a symlink. Return None if absent."""
    _refuse_symlink(path)
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW | CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise StoreError(f'{path}: store file must not be a symlink') from None
        raise
    with os.fdopen(fd, 'r', encoding='utf-8') as handle:
        return handle.read()


def _write_atomic(path, text):
    """Write `text` to a new private file beside `path` (mode 0600) and replace `path` in one step."""
    path = Path(path)
    _refuse_symlink(path)
    scratch = path.parent / f'.{path.name}-{secrets.token_hex(6)}'
    fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW | CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(scratch, path)
    except BaseException:
        try:
            os.unlink(scratch)
        except OSError:
            pass
        raise


def _append_jsonl_line(path, entry):
    """Append one complete JSON line to `path` (mode 0600) without touching earlier bytes."""
    path = Path(path)
    _refuse_symlink(path)
    payload = (json.dumps(entry, ensure_ascii=False) + '\n').encode('utf-8')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | NOFOLLOW | CLOEXEC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        size = os.fstat(fd).st_size
        view = memoryview(payload)
        written = 0
        try:
            while written < len(view):
                written += os.write(fd, view[written:])
        except OSError:
            # A part of a line would make the file unreadable: cut back to the old end. The caller holds the lock.
            os.ftruncate(fd, size)
            raise
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_jsonl(path):
    """Read all JSON objects from a JSONL file. Return [] when the file does not exist."""
    raw = _read_text(path)
    if raw is None:
        return []
    entries = []
    # Only LF ends a line: a JSON string can hold U+2028 or U+0085, which `splitlines()` would cut.
    for index, line in enumerate(raw.split('\n'), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as error:
            raise StoreError(f'{path}:{index}: invalid JSON ({error})') from None
        if not isinstance(item, dict):
            raise StoreError(f'{path}:{index}: expected a JSON object')
        entries.append(item)
    return entries


# ---------------------------------------------------------------------------
# Initiatives
# ---------------------------------------------------------------------------
def default_initiatives():
    """Load the shipped default initiatives list."""
    raw = DEFAULT_INITIATIVES_PATH.read_text(encoding='utf-8')
    data = json.loads(raw)
    return _validate_initiatives(data, DEFAULT_INITIATIVES_PATH)


def _validate_initiatives(data, source):
    if not isinstance(data, list):
        raise StoreError(f'{source}: must be a JSON array')
    cleaned = []
    seen = set()
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise StoreError(f'{source}[{index}]: must be a JSON object')
        init_id = item.get('id')
        name = item.get('name')
        goal = item.get('goal')
        if not isinstance(init_id, str) or not init_id.strip():
            raise StoreError(f'{source}[{index}].id: must be a non-empty string')
        if not isinstance(name, str) or not name.strip():
            raise StoreError(f'{source}[{index}].name: must be a non-empty string')
        if not isinstance(goal, str):
            raise StoreError(f'{source}[{index}].goal: must be a string')
        if init_id in seen:
            raise StoreError(f'{source}[{index}].id: duplicate initiative id {init_id!r}')
        seen.add(init_id)
        cleaned.append({'id': init_id, 'name': name, 'goal': goal})
    return cleaned


def _ensure_initiatives_unlocked(folder):
    """Read `initiatives.json`, seeding it from defaults when absent. Caller holds the store lock."""
    path = folder / INITIATIVES_FILE
    raw = _read_text(path)
    if raw is None:
        items = default_initiatives()
        _write_atomic(path, json.dumps(items, indent=2, ensure_ascii=False) + '\n')
        return items
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise StoreError(f'{path}: invalid JSON ({error})') from None
    return _validate_initiatives(data, path)


def load_initiatives(store=None):
    """Return the configured initiatives list, writing the default file when absent."""
    with store_lock(travelr_dir(store)) as folder:
        return _ensure_initiatives_unlocked(folder)


# ---------------------------------------------------------------------------
# Helpers: slugify, string safety, word count, job validation
# ---------------------------------------------------------------------------
def slugify(title):
    """Lower-case ASCII letters and digits with single '-' between words."""
    normalized = unicodedata.normalize('NFKD', title).encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'[^a-z0-9]+', '-', normalized).strip('-')


def _word_count(text):
    return len(text.split())


def _check_string_safety(field, value, errors):
    """Check the universal string rule: no http, no <, no line break, no control character."""
    if HTTP_RE.search(value):
        errors.append(f'{field}: must not contain http')
    if '<' in value:
        errors.append(f'{field}: must not contain <')
    if any(ch in LINE_BREAK_CHARS for ch in value):
        errors.append(f'{field}: must not contain a line break')
    if any(unicodedata.category(ch) in ('Cc', 'Cs') and ch not in LINE_BREAK_CHARS for ch in value):
        errors.append(f'{field}: must not contain a control character')


def _validate_job_header(job):
    if not isinstance(job, dict):
        raise JobError('job: must be a dict')
    for key in ('sessionKey', 'repo', 'host'):
        value = job.get(key)
        if not isinstance(value, str) or not value.strip():
            raise JobError(f'job.{key}: must be a non-empty string')
    ended_at = job.get('endedAt')
    if not isinstance(ended_at, str) or store_lib.parse_time(ended_at) is None:
        raise JobError('job.endedAt: must be an ISO 8601 timestamp with timezone')


def validate_job(job):
    """Validate the full job input dict and return lookup sets/maps for record checking."""
    _validate_job_header(job)
    if 'outcome' in job and job['outcome'] is not None and not isinstance(job['outcome'], str):
        raise JobError('job.outcome: must be a string or null')

    events = job.get('events')
    if not isinstance(events, list):
        raise JobError('job.events: must be a list')
    events_by_id = {}
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise JobError(f'job.events[{index}]: must be a dict')
        eid = event.get('id')
        etype = event.get('type')
        etext = event.get('text')
        if not isinstance(eid, str) or not eid.strip():
            raise JobError(f'job.events[{index}].id: must be a non-empty string')
        if eid in events_by_id:
            raise JobError(f'job.events[{index}].id: duplicate event id {eid!r}')
        if etype not in EVENT_TYPES:
            raise JobError(f'job.events[{index}].type: must be one of {", ".join(EVENT_TYPES)}')
        if not isinstance(etext, str):
            raise JobError(f'job.events[{index}].text: must be a string')
        if etype == 'merge' and not isinstance(event.get('integration'), bool):
            raise JobError(f'job.events[{index}].integration: merge event must set boolean integration')
        for optional_key in ('ref', 'href'):
            if optional_key in event and event[optional_key] is not None and not isinstance(event[optional_key], str):
                raise JobError(f'job.events[{index}].{optional_key}: must be a string or null')
        events_by_id[eid] = event

    workstreams = job.get('workstreams')
    if not isinstance(workstreams, list):
        raise JobError('job.workstreams: must be a list')
    workstream_ids = set()
    for index, item in enumerate(workstreams):
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id'].strip():
            raise JobError(f'job.workstreams[{index}].id: must be a non-empty string')
        workstream_ids.add(item['id'])

    initiatives = job.get('initiatives')
    if not isinstance(initiatives, list):
        raise JobError('job.initiatives: must be a list')
    initiative_ids = set()
    for index, item in enumerate(initiatives):
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id'].strip():
            raise JobError(f'job.initiatives[{index}].id: must be a non-empty string')
        initiative_ids.add(item['id'])

    open_issues = job.get('openIssues')
    if not isinstance(open_issues, list):
        raise JobError('job.openIssues: must be a list')
    open_issue_numbers = set()
    for index, item in enumerate(open_issues):
        if not isinstance(item, dict) or type(item.get('number')) is not int:
            raise JobError(f'job.openIssues[{index}].number: must be an integer')
        open_issue_numbers.add(item['number'])

    return {
        'events': events_by_id,
        'workstream_ids': workstream_ids,
        'initiative_ids': initiative_ids,
        'open_issue_numbers': open_issue_numbers,
    }


# ---------------------------------------------------------------------------
# Record check
# ---------------------------------------------------------------------------
def _check_evidence_list(field, value, event_ids, min_len, max_len, errors):
    if not isinstance(value, list):
        errors.append(f'{field}: must be a list of event ids')
        return
    if len(value) < min_len or len(value) > max_len:
        if min_len == max_len:
            errors.append(f'{field}: must contain exactly {min_len} event id(s)')
        else:
            errors.append(f'{field}: must contain {min_len} to {max_len} event ids')
    for idx, eid in enumerate(value):
        item_field = f'{field}[{idx}]'
        if not isinstance(eid, str):
            errors.append(f'{item_field}: must be a string event id')
            continue
        _check_string_safety(item_field, eid, errors)
        if eid not in event_ids:
            errors.append(f'{item_field}: event id {eid!r} is not in job events')


def check_record(record, job):
    """Validate one session record against `job`. Return a list of broken rule strings (empty when valid)."""
    lookup = validate_job(job)
    errors = []

    if not isinstance(record, dict):
        return ['record: must be a JSON object']

    for key in sorted(RECORD_KEYS - record.keys()):
        errors.append(f'{key}: missing required field')
    for key in sorted(record.keys() - RECORD_KEYS):
        errors.append(f'{key}: unknown field')

    if 'schemaVersion' in record:
        version = record['schemaVersion']
        if type(version) is not int or version != RECORD_SCHEMA_VERSION:
            errors.append(f'schemaVersion: must be integer {RECORD_SCHEMA_VERSION}')

    if 'sessionKey' in record:
        session_key = record['sessionKey']
        if not isinstance(session_key, str):
            errors.append('sessionKey: must be a string')
        else:
            _check_string_safety('sessionKey', session_key, errors)
            if session_key != job['sessionKey']:
                errors.append('sessionKey: must equal job sessionKey')

    kind = record.get('kind')
    if 'kind' in record:
        if not isinstance(kind, str):
            errors.append('kind: must be a string')
        else:
            _check_string_safety('kind', kind, errors)
            if kind not in KINDS:
                errors.append(f'kind: must be one of {", ".join(KINDS)}')

    if 'outcome' in record:
        outcome = record['outcome']
        if not isinstance(outcome, str):
            errors.append('outcome: must be a string')
        else:
            _check_string_safety('outcome', outcome, errors)
            words = _word_count(outcome)
            if not 1 <= words <= 12:
                errors.append('outcome: must contain 1 to 12 words')

    if 'nextStep' in record:
        next_step = record['nextStep']
        if not isinstance(next_step, str):
            errors.append('nextStep: must be a string')
        else:
            _check_string_safety('nextStep', next_step, errors)
            if next_step != 'unknown':
                words = _word_count(next_step)
                if not 2 <= words <= 16:
                    errors.append('nextStep: must be 2 to 16 words or unknown')

    if 'workstreams' in record:
        ws_list = record['workstreams']
        if not isinstance(ws_list, list):
            errors.append('workstreams: must be a list')
        else:
            if len(ws_list) > 4:
                errors.append('workstreams: must contain 0 to 4 entries')
            if kind == 'no-change' and len(ws_list) > 0:
                errors.append('workstreams: must be empty when kind is no-change')
            _check_workstreams(ws_list, lookup, errors)

    return errors


def _check_workstreams(ws_list, lookup, errors):
    event_ids = lookup['events']
    job_ws_ids = lookup['workstream_ids']
    job_init_ids = lookup['initiative_ids']
    job_issue_nums = lookup['open_issue_numbers']

    new_count = 0
    seen_refs = set()
    seen_resolved_ids = set()

    for idx, entry in enumerate(ws_list):
        prefix = f'workstreams[{idx}]'
        if not isinstance(entry, dict):
            errors.append(f'{prefix}: must be a JSON object')
            continue

        for key in sorted(WORKSTREAM_KEYS - entry.keys()):
            errors.append(f'{prefix}.{key}: missing required field')
        for key in sorted(entry.keys() - WORKSTREAM_KEYS):
            errors.append(f'{prefix}.{key}: unknown field')

        ref = entry.get('ref')
        resolved_id = None
        dup_ref = False
        if 'ref' in entry:
            if ref is None:
                new_count += 1
            elif not isinstance(ref, str):
                errors.append(f'{prefix}.ref: must be a workstream id string or null')
            else:
                _check_string_safety(f'{prefix}.ref', ref, errors)
                if ref not in job_ws_ids:
                    errors.append(f'{prefix}.ref: unknown workstream id {ref!r}')
                if ref in seen_refs:
                    errors.append(f'{prefix}.ref: duplicate ref {ref!r}')
                    dup_ref = True
                else:
                    seen_refs.add(ref)
                resolved_id = ref

        if 'ref' in entry and ref is None:
            if 'newTitle' in entry:
                title = entry['newTitle']
                if not isinstance(title, str):
                    errors.append(f'{prefix}.newTitle: required string when ref is null')
                else:
                    _check_string_safety(f'{prefix}.newTitle', title, errors)
                    if not 2 <= _word_count(title) <= 6:
                        errors.append(f'{prefix}.newTitle: must contain 2 to 6 words')
                    slug = slugify(title)
                    if not slug:
                        errors.append(f'{prefix}.newTitle: must contain at least one letter or digit')
                    else:
                        resolved_id = slug
            if 'newPurpose' in entry:
                purpose = entry['newPurpose']
                if not isinstance(purpose, str):
                    errors.append(f'{prefix}.newPurpose: required string when ref is null')
                else:
                    _check_string_safety(f'{prefix}.newPurpose', purpose, errors)
                    if not 4 <= _word_count(purpose) <= 20:
                        errors.append(f'{prefix}.newPurpose: must contain 4 to 20 words')
        elif 'ref' in entry and ref is not None:
            if 'newTitle' in entry and entry['newTitle'] is not None:
                errors.append(f'{prefix}.newTitle: must be null when ref is set')
            if 'newPurpose' in entry and entry['newPurpose'] is not None:
                errors.append(f'{prefix}.newPurpose: must be null when ref is set')

        if resolved_id is not None:
            if resolved_id in seen_resolved_ids:
                if not dup_ref:
                    field_name = f'{prefix}.newTitle' if ref is None else f'{prefix}.ref'
                    errors.append(f'{field_name}: resolves to duplicate workstream id {resolved_id!r}')
            else:
                seen_resolved_ids.add(resolved_id)

        stage = entry.get('stage')
        stage_valid = False
        if 'stage' in entry:
            if not isinstance(stage, str):
                errors.append(f'{prefix}.stage: must be a string')
            else:
                _check_string_safety(f'{prefix}.stage', stage, errors)
                if stage not in STAGES:
                    errors.append(f'{prefix}.stage: must be one of {", ".join(STAGES)}')
                else:
                    stage_valid = True

        if 'stageEvidence' in entry:
            min_ev = 0 if (stage_valid and stage == 'unchanged') else 1
            _check_evidence_list(f'{prefix}.stageEvidence', entry['stageEvidence'], event_ids, min_ev, 3, errors)

        if 'milestone' in entry and 'milestoneEvidence' in entry:
            milestone = entry['milestone']
            ms_ev = entry['milestoneEvidence']
            if milestone is None and ms_ev is None:
                pass
            elif milestone is None or ms_ev is None:
                errors.append(f'{prefix}.milestone: milestone and milestoneEvidence must both be null or both be set')
            else:
                if not isinstance(milestone, str):
                    errors.append(f'{prefix}.milestone: must be a string or null')
                else:
                    _check_string_safety(f'{prefix}.milestone', milestone, errors)
                    if not 3 <= _word_count(milestone) <= 14:
                        errors.append(f'{prefix}.milestone: must contain 3 to 14 words')
                _check_evidence_list(f'{prefix}.milestoneEvidence', ms_ev, event_ids, 1, 3, errors)
        else:
            if 'milestone' in entry and entry['milestone'] is not None:
                milestone = entry['milestone']
                if not isinstance(milestone, str):
                    errors.append(f'{prefix}.milestone: must be a string or null')
                else:
                    _check_string_safety(f'{prefix}.milestone', milestone, errors)
            if 'milestoneEvidence' in entry and entry['milestoneEvidence'] is not None:
                _check_evidence_list(f'{prefix}.milestoneEvidence', entry['milestoneEvidence'], event_ids, 1, 3, errors)

        if 'initiative' in entry:
            init_val = entry['initiative']
            if not isinstance(init_val, str):
                errors.append(f'{prefix}.initiative: must be a string')
            else:
                _check_string_safety(f'{prefix}.initiative', init_val, errors)
                if init_val not in ('unsorted', 'unchanged') and init_val not in job_init_ids:
                    errors.append(f'{prefix}.initiative: must be an input initiative id, unsorted, or unchanged')

        if 'issueLinks' in entry:
            links = entry['issueLinks']
            if not isinstance(links, list):
                errors.append(f'{prefix}.issueLinks: must be a list')
            else:
                if len(links) > 5:
                    errors.append(f'{prefix}.issueLinks: must contain 0 to 5 entries')
                for link_idx, link in enumerate(links):
                    lprefix = f'{prefix}.issueLinks[{link_idx}]'
                    if not isinstance(link, dict):
                        errors.append(f'{lprefix}: must be a JSON object')
                        continue
                    for key in sorted(ISSUE_LINK_KEYS - link.keys()):
                        errors.append(f'{lprefix}.{key}: missing required field')
                    for key in sorted(link.keys() - ISSUE_LINK_KEYS):
                        errors.append(f'{lprefix}.{key}: unknown field')
                    if 'number' in link:
                        num = link['number']
                        if type(num) is not int:
                            errors.append(f'{lprefix}.number: must be an integer')
                        elif num not in job_issue_nums:
                            errors.append(f'{lprefix}.number: issue {num} is not in job openIssues')
                    if 'evidence' in link:
                        ev = link['evidence']
                        if not isinstance(ev, str):
                            errors.append(f'{lprefix}.evidence: must be a string event id')
                        else:
                            _check_string_safety(f'{lprefix}.evidence', ev, errors)
                            if ev not in event_ids:
                                errors.append(f'{lprefix}.evidence: event id {ev!r} is not in job events')

    if new_count > 2:
        errors.append('workstreams: at most 2 new workstreams allowed in one record')


# ---------------------------------------------------------------------------
# Record store writes: add_record, mark_failed
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Issue mention extraction (code-owned facts from session events)
# ---------------------------------------------------------------------------
def extract_issue_numbers(event_type, text):
    """Return unique issue numbers named in `text` for `event_type`, in first-seen order.

    Commit, merge and report events match `#<n>` with no letter or digit directly before or after it.
    Report events also match `issue <n>` and `ticket <n>` (case-insensitive, whole words).
    """
    if event_type not in LINK_EVENT_TYPES or not isinstance(text, str) or not text:
        return []
    matches = list(HASH_ISSUE_RE.finditer(text))
    if event_type == 'report':
        matches.extend(WORD_ISSUE_RE.finditer(text))
        matches.sort(key=lambda m: m.start())
    found = []
    seen = set()
    for match in matches:
        num = int(match.group(1))
        if num not in seen:
            seen.add(num)
            found.append(num)
    return found


def extract_issue_mentions(events):
    """Build the code-owned `issueMentions` list from a session's events."""
    mentions = []
    for event in events:
        if not isinstance(event, dict):
            continue
        etype = event.get('type')
        if etype not in LINK_EVENT_TYPES:
            continue
        numbers = extract_issue_numbers(etype, event.get('text', ''))
        if not numbers:
            continue
        eid = event.get('id') if isinstance(event.get('id'), str) else ''
        ref = event.get('ref') if isinstance(event.get('ref'), str) and event.get('ref') else None
        href = event.get('href') if isinstance(event.get('href'), str) and event.get('href') else None
        for num in numbers:
            item = {'number': num, 'eventId': eid, 'type': etype}
            if etype == 'merge':
                item['integration'] = event.get('integration') is True
            if ref is not None:
                item['ref'] = ref
            if href is not None:
                item['href'] = href
            mentions.append(item)
    return mentions


def _entry_issue_mentions(entry):
    """Read stored `issueMentions`, falling back to `evidenceEvents` for older records."""
    if 'issueMentions' in entry and isinstance(entry['issueMentions'], list):
        return entry['issueMentions']
    evidence = entry.get('evidenceEvents')
    if isinstance(evidence, dict):
        return extract_issue_mentions(evidence.values())
    return []


def _referenced_event_ids(record):
    """All event ids referenced anywhere in an accepted record, in first-seen order."""
    seen = []
    seen_set = set()

    def add(eid):
        if eid not in seen_set:
            seen_set.add(eid)
            seen.append(eid)

    for ws in record['workstreams']:
        for eid in ws['stageEvidence']:
            add(eid)
        if ws['milestoneEvidence'] is not None:
            for eid in ws['milestoneEvidence']:
                add(eid)
        for link in ws['issueLinks']:
            add(link['evidence'])
    return seen


def add_record(record, job, store=None, now=None):
    """Check `record` against `job`; append to `records.jsonl` when valid and return [].

    A rejected record or duplicate `sessionKey` changes nothing and returns the broken rules.
    A manual retry of a previously failed session appends the accepted record and removes that
    session's line from `failed.jsonl` by an atomic rewrite.
    """
    errors = check_record(record, job)
    if errors:
        return errors

    lookup = validate_job(job)
    events_by_id = lookup['events']
    session_key = record['sessionKey']
    written_at = store_lib.iso(now or store_lib.now_utc())

    with store_lock(travelr_dir(store)) as folder:
        records_path = folder / RECORDS_FILE
        existing = _read_jsonl(records_path)
        for item in existing:
            existing_key = item.get('sessionKey') or (item.get('record') or {}).get('sessionKey')
            if existing_key == session_key:
                return ['sessionKey: an accepted record for this sessionKey already exists']

        evidence_events = {eid: dict(events_by_id[eid]) for eid in _referenced_event_ids(record)}
        stored = {
            'sessionKey': session_key,
            'repo': job['repo'],
            'host': job['host'],
            'endedAt': job['endedAt'],
            'record': record,
            'evidenceEvents': evidence_events,
            'issueMentions': extract_issue_mentions(job['events']),
            'writtenAt': written_at,
        }
        # Read the failed list before the append, so that a broken file stops the call before the record is stored.
        failed_path = folder / FAILED_FILE
        failed_entries = _read_jsonl(failed_path)
        _append_jsonl_line(records_path, stored)
        kept_failed = [item for item in failed_entries if item.get('sessionKey') != session_key]
        if len(kept_failed) != len(failed_entries):
            body = ''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in kept_failed)
            _write_atomic(failed_path, body)

    return []


def mark_failed(job, rules, store=None, now=None):
    """Record a rejected session in `failed.jsonl`. Refuses if `sessionKey` already succeeded."""
    _validate_job_header(job)
    if not isinstance(rules, list) or not rules or not all(isinstance(r, str) and r.strip() for r in rules):
        raise ValueError('rules: must be a non-empty list of non-empty strings')

    session_key = job['sessionKey']
    entry = {
        'sessionKey': session_key,
        'repo': job['repo'],
        'host': job['host'],
        'endedAt': job['endedAt'],
        'rules': list(rules),
        'writtenAt': store_lib.iso(now or store_lib.now_utc()),
    }

    with store_lock(travelr_dir(store)) as folder:
        existing_records = _read_jsonl(folder / RECORDS_FILE)
        for item in existing_records:
            existing_key = item.get('sessionKey') or (item.get('record') or {}).get('sessionKey')
            if existing_key == session_key:
                raise StoreError(f'sessionKey {session_key!r} already has an accepted record')

        failed_path = folder / FAILED_FILE
        failed_entries = _read_jsonl(failed_path)
        kept = [item for item in failed_entries if item.get('sessionKey') != session_key]
        if len(kept) == len(failed_entries):
            _append_jsonl_line(failed_path, entry)
        else:
            kept.append(entry)
            body = ''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in kept)
            _write_atomic(failed_path, body)

    return entry


# ---------------------------------------------------------------------------
# Fold rules: page_data and write_page
# ---------------------------------------------------------------------------
def _push_names_tag(text):
    return isinstance(text, str) and TAG_PUSH_RE.search(text) is not None


def _stage_proven(claimed, events):
    if claimed in ('idea', 'planned'):
        return any(ev.get('type') in ('owner', 'report') for ev in events)
    if claimed == 'in progress':
        return any(ev.get('type') in ('commit', 'pane') for ev in events)
    if claimed == 'merged':
        return any(ev.get('type') == 'merge' and ev.get('integration') is True for ev in events)
    if claimed == 'released':
        return any(
            ev.get('type') == 'tag' or (ev.get('type') == 'push' and _push_names_tag(ev.get('text', '')))
            for ev in events
        )
    if claimed in ('parked', 'dropped'):
        return any(ev.get('type') == 'owner' for ev in events)
    return False


def _apply_stage(ws, is_new, claimed, events):
    if claimed == 'unchanged':
        return
    if not _stage_proven(claimed, events):
        ws['stageNote'] = STAGE_NOTE_UNPROVEN
        return
    if is_new or claimed in ('parked', 'dropped'):
        ws['stage'] = claimed
        ws['stageNote'] = None
        return

    current = ws['stage']
    if current in STAGE_ORDER and claimed in STAGE_ORDER and STAGE_ORDER[claimed] < STAGE_ORDER[current]:
        reopen_with_commit = (
            current in ('merged', 'released')
            and claimed == 'in progress'
            and any(ev.get('type') == 'commit' for ev in events)
        )
        if not reopen_with_commit:
            ws['stageNote'] = STAGE_NOTE_UNPROVEN
            return

    ws['stage'] = claimed
    ws['stageNote'] = None


def _event_source(event, session_key):
    """Build a source object from an evidence event when it has `ref` and `href`, else kind `session`."""
    if isinstance(event, dict):
        kind = EVENT_SOURCE_KIND.get(event.get('type'))
        ref = event.get('ref')
        href = event.get('href')
        if kind and isinstance(ref, str) and ref and isinstance(href, str) and href:
            return {'kind': kind, 'label': ref, 'href': href}
    return {'kind': 'session', 'label': session_key, 'href': ''}


def _session_source(record, evidence_events):
    """Pick the best source link for a session row from its milestone or stage evidence events."""
    session_key = record['sessionKey']
    for key in ('milestoneEvidence', 'stageEvidence'):
        for ws in record['workstreams']:
            eids = ws.get(key) or []
            for eid in eids:
                ev = evidence_events.get(eid)
                if isinstance(ev, dict):
                    kind = EVENT_SOURCE_KIND.get(ev.get('type'))
                    ref = ev.get('ref')
                    href = ev.get('href')
                    if kind and isinstance(ref, str) and ref and isinstance(href, str) and href:
                        return {'kind': kind, 'label': ref, 'href': href}
    return {'kind': 'session', 'label': session_key, 'href': ''}


def _parse_entry_time(entry, source, index):
    ended_at = entry.get('endedAt')
    parsed = store_lib.parse_time(ended_at)
    if parsed is None:
        raise StoreError(f'{source}:{index}: invalid endedAt {ended_at!r}')
    return parsed


def _issue_sort_ts(value):
    parsed = store_lib.parse_time(value)
    return parsed.timestamp() if parsed is not None else -1.0


def _fold_issue_context_unlocked(folder):
    """Load tracker settings, token metadata status (never token bytes), and stored issues."""
    import travelr_issues as issues_lib

    try:
        issue_cfg = issues_lib.load_issue_config()
    except store_lib.ConfigError as error:
        raise StoreError(str(error)) from None
    token_status, _token_reason = issues_lib.inspect_token_file(issues_lib.resolve_token_path(issue_cfg))
    store_error = False
    try:
        stored_repos = issues_lib.read_issues_store_unlocked(folder)['repos']
    except StoreError:
        # A broken, linked or newer `issues.json` must not stop the page or a model job: fold with no issue data,
        # and show the fault on the page, because no later read can repair the file.
        stored_repos = {}
        store_error = True
    return issue_cfg, token_status, stored_repos, store_error


def processed_repos_and_issue_refs_unlocked(folder):
    """Return `(sorted_repos, refs_by_repo)` from `records.jsonl` and `failed.jsonl`.

    `sorted_repos` is every repository that has a processed (accepted or failed) session.
    `refs_by_repo[repo]` is unique issue numbers named by accepted records of `repo`,
    ordered newest session first so closed-issue lookups prioritize recent work.
    Caller holds `store_lock`.
    """
    records_path = folder / RECORDS_FILE
    failed_path = folder / FAILED_FILE
    raw_records = _read_jsonl(records_path)
    raw_failed = _read_jsonl(failed_path)

    repos = set()
    indexed = []
    for index, entry in enumerate(raw_records, 1):
        parsed_time = _parse_entry_time(entry, records_path, index)
        repo = entry.get('repo')
        record = entry.get('record')
        if not isinstance(repo, str) or not repo or not isinstance(record, dict):
            raise StoreError(f'{records_path}:{index}: missing valid record or repo')
        repos.add(repo)
        indexed.append((parsed_time, index, entry))

    for index, entry in enumerate(raw_failed, 1):
        _parse_entry_time(entry, failed_path, index)
        repo = entry.get('repo')
        if not isinstance(repo, str) or not repo:
            raise StoreError(f'{failed_path}:{index}: missing valid repo')
        repos.add(repo)

    indexed.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    refs_by_repo = {repo: [] for repo in repos}
    seen_by_repo = {repo: set() for repo in repos}

    def note_ref(repo_name, num):
        if type(num) is int and num >= 1 and num not in seen_by_repo[repo_name]:
            seen_by_repo[repo_name].add(num)
            refs_by_repo[repo_name].append(num)

    for _parsed_time, _index, entry in indexed:
        repo = entry['repo']
        for mention in _entry_issue_mentions(entry):
            if isinstance(mention, dict):
                note_ref(repo, mention.get('number'))
        for ws in entry['record'].get('workstreams') or ():
            if isinstance(ws, dict):
                for link in ws.get('issueLinks') or ():
                    if isinstance(link, dict):
                        note_ref(repo, link.get('number'))

    return sorted(repos), refs_by_repo


def _compute_issue_stale(issue, repo_name, merged_evidence, stale_issue_days, ref_now, drift_info=None):
    """Compute stale mark (`merged`, else `drift`, else `inactive`, else None) for an open issue."""
    if issue.get('state') != 'open':
        return None
    merged_info = merged_evidence.get((repo_name, issue['number']))
    if merged_info is not None:
        return {
            'kind': 'merged',
            'reason': 'open, but its work is merged',
            'detail': merged_info['detail'],
            'evidence': dict(merged_info['evidence']),
        }
    if drift_info is not None:
        return {
            'kind': 'drift',
            'reason': 'the text no longer fits the work',
            'detail': drift_info['detail'],
            'evidence': dict(drift_info['evidence']) if drift_info.get('evidence') else None,
        }
    updated_dt = store_lib.parse_time(issue.get('updatedAt'))
    if updated_dt is not None:
        whole_days = int(max(0.0, (ref_now - updated_dt).total_seconds() / 86400.0))
        if whole_days >= stale_issue_days:
            date_short = updated_dt.astimezone(timezone.utc).strftime('%Y-%m-%d')
            return {
                'kind': 'inactive',
                'reason': f'no activity for {whole_days} days',
                'days': whole_days,
                'detail': f'Last change on {date_short}.',
                'evidence': None,
            }
    return None


def _repo_issue_status(repo_name, repo_store, configured_trackers, token_status, store_error=False):
    """Derive `(issuesReadAt, issuesState, issuesError, issuesErrorAt)` for one repo card."""
    read_at = repo_store.get('readAt') if isinstance(repo_store, dict) else None
    last_error = repo_store.get('lastError') if isinstance(repo_store, dict) else None
    last_error_at = repo_store.get('lastErrorAt') if isinstance(repo_store, dict) else None
    has_tracker = repo_name in configured_trackers

    if not has_tracker:
        return read_at, 'no-tracker', None, None
    if store_error:
        return None, 'error', 'issues store unreadable', None
    if last_error:
        return read_at, 'error', last_error, last_error_at
    if read_at:
        if token_status == 'invalid':
            return read_at, 'error', 'tracker token file refused', None
        return read_at, 'ok', None, None
    if token_status == 'missing':
        return None, 'no-token', None, None
    if token_status == 'invalid':
        return None, 'error', 'tracker token file refused', None
    return None, 'not-read', None, None


def _fold_store_unlocked(folder, now=None):
    """Fold `records.jsonl`, `failed.jsonl`, `initiatives.json`, `issues.json`, and `issue-jobs.json`.

    Returns `(page_data_dict, issue_jobs_context_dict)`.
    """
    import travelr_issue_jobs as issue_jobs_lib

    ref_now = now or store_lib.now_utc()
    initiatives = _ensure_initiatives_unlocked(folder)
    initiative_ids = {item['id'] for item in initiatives}
    issue_cfg, token_status, stored_issues_repos, issues_store_error = _fold_issue_context_unlocked(folder)
    issue_jobs_cache = issue_jobs_lib.read_cache_unlocked(folder)
    stale_issue_days = issue_cfg['staleIssueDays']
    configured_trackers = issue_cfg['trackers']

    records_path = folder / RECORDS_FILE
    failed_path = folder / FAILED_FILE
    raw_records = _read_jsonl(records_path)
    raw_failed = _read_jsonl(failed_path)

    indexed_records = []
    for index, entry in enumerate(raw_records, 1):
        parsed_time = _parse_entry_time(entry, records_path, index)
        record = entry.get('record')
        if (not isinstance(record, dict) or not isinstance(record.get('sessionKey'), str)
                or not isinstance(entry.get('repo'), str) or not isinstance(entry.get('host'), str)):
            raise StoreError(f'{records_path}:{index}: missing valid record, repo, or host')
        indexed_records.append((parsed_time, index, entry))
    indexed_records.sort(key=lambda pair: (pair[0], pair[1]))

    workstreams = {}
    ws_milestones = {}
    sessions = []
    accepted_keys = set()
    repo_latest = {}
    code_links = {}
    proposed_links = {}
    merged_evidence = {}

    def note_repo(repo_name, parsed_time, ended_at):
        prev = repo_latest.get(repo_name)
        if prev is None or parsed_time > prev[0]:
            repo_latest[repo_name] = (parsed_time, ended_at)

    for parsed_time, _index, entry in indexed_records:
        record = entry['record']
        session_key = record['sessionKey']
        repo = entry['repo']
        host = entry['host']
        ended_at = entry['endedAt']
        evidence_events = entry.get('evidenceEvents') or {}

        accepted_keys.add(session_key)
        note_repo(repo, parsed_time, ended_at)
        sessions.append((parsed_time, session_key, {
            'sessionKey': session_key,
            'endedAt': ended_at,
            'repo': repo,
            'host': host,
            'outcome': record['outcome'],
            'state': 'ok',
            'source': _session_source(record, evidence_events),
        }))

        moved_ws_ids = []
        for item in record['workstreams']:
            ws_id = item['ref'] if item['ref'] is not None else slugify(item['newTitle'])
            moved_ws_ids.append(ws_id)
            ws = workstreams.get(ws_id)
            is_new = ws is None
            if is_new:
                ws = {
                    'id': ws_id,
                    'title': item['newTitle'] if item['newTitle'] is not None else ws_id,
                    'purpose': item['newPurpose'] if item['newPurpose'] is not None else '',
                    'stage': 'idea',
                    'stageNote': None,
                    'initiative': 'unsorted',
                    'repos': [],
                    'milestone': None,
                    'milestoneDate': None,
                    'milestoneSource': None,
                    'nextStep': 'unknown',
                    'updatedAt': ended_at,
                    'issues': [],
                }
                workstreams[ws_id] = ws

            if repo not in ws['repos']:
                ws['repos'].append(repo)
            ws['updatedAt'] = ended_at
            ws['nextStep'] = record['nextStep']

            claimed_init = item['initiative']
            if claimed_init != 'unchanged':
                ws['initiative'] = claimed_init if claimed_init in initiative_ids else 'unsorted'
            elif ws['initiative'] not in initiative_ids:
                ws['initiative'] = 'unsorted'

            stage_events = [evidence_events[eid] for eid in item['stageEvidence'] if eid in evidence_events]
            _apply_stage(ws, is_new, item['stage'], stage_events)

            if item['milestone'] is not None:
                first_eid = item['milestoneEvidence'][0]
                ms_source = _event_source(evidence_events.get(first_eid), session_key)
                ws['milestone'] = item['milestone']
                ws['milestoneDate'] = ended_at
                ws['milestoneSource'] = ms_source
                ws_milestones.setdefault(ws_id, []).append({
                    'text': item['milestone'],
                    'date': ended_at,
                    'source': ms_source,
                })

            for link in item.get('issueLinks') or ():
                num = link.get('number') if isinstance(link, dict) else None
                if type(num) is int and num >= 1:
                    proposed_links[(repo, num)] = ws_id

        for mention in _entry_issue_mentions(entry):
            if not isinstance(mention, dict):
                continue
            num = mention.get('number')
            mtype = mention.get('type')
            if type(num) is not int or num < 1:
                continue
            if mtype in LINK_EVENT_TYPES and len(moved_ws_ids) == 1:
                code_links[(repo, num)] = moved_ws_ids[0]
            if mtype == 'merge' and mention.get('integration') is True:
                ref = mention.get('ref') if isinstance(mention.get('ref'), str) and mention.get('ref') else ''
                href = mention.get('href') if isinstance(mention.get('href'), str) and mention.get('href') else ''
                label = ref or session_key
                detail = f'Named by integration merge {ref}' if ref else f'Named by integration merge in {session_key}'
                merged_evidence[(repo, num)] = {
                    'evidence': {'kind': 'merge', 'label': label, 'href': href},
                    'detail': detail,
                }

    for index, entry in enumerate(raw_failed, 1):
        parsed_time = _parse_entry_time(entry, failed_path, index)
        session_key = entry.get('sessionKey')
        repo = entry.get('repo')
        host = entry.get('host')
        if not isinstance(session_key, str) or not session_key or not isinstance(repo, str) or not isinstance(host, str):
            raise StoreError(f'{failed_path}:{index}: missing valid sessionKey, repo, or host')
        if session_key in accepted_keys:
            continue
        ended_at = entry['endedAt']
        note_repo(repo, parsed_time, ended_at)
        sessions.append((parsed_time, session_key, {
            'sessionKey': session_key,
            'endedAt': ended_at,
            'repo': repo,
            'host': host,
            'outcome': '',
            'state': 'update failed',
            'source': None,
        }))

    recent_milestones_by_ws = {
        ws_id: list(reversed(items[-3:]))
        for ws_id, items in ws_milestones.items()
    }

    unsorted_by_repo = {}
    repo_status_map = {}
    proposed_updates_sortable = []
    code_linked_open_issues = []
    for repo_name in repo_latest:
        repo_store = stored_issues_repos.get(repo_name)
        repo_status_map[repo_name] = _repo_issue_status(
            repo_name, repo_store, configured_trackers, token_status, issues_store_error
        )
        raw_issues = repo_store.get('issues', []) if isinstance(repo_store, dict) else []
        unsorted = []
        for iss in raw_issues:
            key = (repo_name, iss['number'])
            ws_id = code_links.get(key)
            link_kind = 'code' if ws_id is not None else None
            if ws_id is None:
                ws_id = proposed_links.get(key)
                if ws_id is not None:
                    link_kind = 'proposed'

            is_code_linked_open = (
                iss['state'] == 'open'
                and link_kind == 'code'
                and ws_id is not None
                and ws_id in workstreams
            )
            recent_milestones = recent_milestones_by_ws.get(ws_id, []) if is_code_linked_open else []

            drift_info = None
            if is_code_linked_open:
                ws_obj = workstreams[ws_id]
                code_linked_open_issues.append({
                    'repo': repo_name,
                    'issue': dict(iss),
                    'workstream': {
                        'id': ws_obj['id'],
                        'title': ws_obj['title'],
                        'purpose': ws_obj['purpose'],
                        'stage': ws_obj['stage'],
                        'milestone': ws_obj['milestone'],
                        'milestoneDate': ws_obj['milestoneDate'],
                        'milestoneSource': dict(ws_obj['milestoneSource']) if ws_obj['milestoneSource'] else None,
                    },
                    'recentMilestones': [
                        {
                            'text': m['text'],
                            'date': m['date'],
                            'source': dict(m['source']) if m.get('source') else None,
                        }
                        for m in recent_milestones
                    ],
                    'mergedInfo': merged_evidence.get(key),
                })
                if key not in merged_evidence and 'bodyExcerpt' in iss and recent_milestones:
                    d_key = issue_jobs_lib.drift_cache_key(
                        iss['title'], iss['bodyExcerpt'], recent_milestones[0]['date'], ws_id,
                    )
                    cached_drift = issue_jobs_lib.lookup_drift_result(
                        issue_jobs_cache, repo_name, iss['number'], d_key,
                    )
                    if cached_drift is not None and cached_drift.get('drifted') is True:
                        drift_info = {
                            'detail': cached_drift['detail'],
                            'evidence': dict(ws_obj['milestoneSource']) if ws_obj.get('milestoneSource') else None,
                        }

            stale = _compute_issue_stale(
                iss, repo_name, merged_evidence, stale_issue_days, ref_now, drift_info=drift_info,
            )
            issue_obj = {
                'number': iss['number'],
                'repo': repo_name,
                'title': iss['title'],
                'state': iss['state'],
                'labels': list(iss['labels']),
                'updatedAt': iss['updatedAt'],
                'comments': iss['comments'],
                'href': iss['href'],
                'stale': stale,
            }
            if ws_id is not None and ws_id in workstreams:
                issue_obj['linkKind'] = link_kind
                workstreams[ws_id]['issues'].append(issue_obj)
            elif iss['state'] == 'open':
                unsorted.append(issue_obj)

            if is_code_linked_open and stale is not None:
                ws_obj = workstreams[ws_id]
                draft_kind, draft_key = issue_jobs_lib.draft_kind_and_key(
                    iss, stale, ws_obj, recent_milestones,
                )
                cached_draft = issue_jobs_lib.lookup_draft_result(
                    issue_jobs_cache, repo_name, iss['number'], draft_kind, draft_key,
                )
                if cached_draft is not None:
                    sort_key = (
                        issue_jobs_lib.DRAFT_KIND_ORDER[draft_kind],
                        -_issue_sort_ts(iss['updatedAt']),
                        repo_name,
                        iss['number'],
                    )
                    proposed_updates_sortable.append((sort_key, {
                        'id': f'{repo_name}#{iss["number"]}:{issue_jobs_lib.DRAFT_KIND_SLUG[draft_kind]}',
                        'kind': draft_kind,
                        'repo': repo_name,
                        'issueNumber': iss['number'],
                        'issueTitle': iss['title'],
                        'staleReason': stale['reason'],
                        'evidence': dict(stale['evidence']) if stale.get('evidence') else None,
                        'draftLines': cached_draft['draft'],
                    }))

        unsorted.sort(key=lambda item: (_issue_sort_ts(item['updatedAt']), item['number']), reverse=True)
        unsorted_by_repo[repo_name] = unsorted

    for ws in workstreams.values():
        ws['issues'].sort(key=lambda item: (item['repo'], item['number']))

    proposed_updates_sortable.sort(key=lambda pair: pair[0])
    proposed_updates = [pair[1] for pair in proposed_updates_sortable]

    sessions.sort(key=lambda item: (item[0], item[1]), reverse=True)
    sorted_workstreams = sorted(
        workstreams.values(),
        key=lambda ws: (store_lib.parse_time(ws['updatedAt']), ws['id']),
        reverse=True,
    )
    sorted_repos = []
    for name, (_parsed_time, ended_at) in sorted(
        repo_latest.items(),
        key=lambda pair: (pair[1][0], pair[0]),
        reverse=True,
    ):
        read_at, issues_state, issues_error, issues_error_at = repo_status_map[name]
        sorted_repos.append({
            'name': name,
            'lastSessionAt': ended_at,
            'unsortedIssues': unsorted_by_repo.get(name, []),
            'issuesReadAt': read_at,
            'issuesState': issues_state,
            'issuesError': issues_error,
            'issuesErrorAt': issues_error_at,
        })

    data = {
        'schemaVersion': PAGE_SCHEMA_VERSION,
        'generatedAt': store_lib.iso(ref_now),
        'staleIssueDays': stale_issue_days,
        'sessions': [item[2] for item in sessions],
        'initiatives': initiatives,
        'workstreams': sorted_workstreams,
        'repos': sorted_repos,
        'proposedUpdates': proposed_updates,
    }
    context = {
        'codeLinkedOpenIssues': code_linked_open_issues,
        'staleIssueDays': stale_issue_days,
    }
    return data, context


def _page_data_unlocked(folder, now=None):
    """Fold `records.jsonl`, `failed.jsonl`, `initiatives.json`, `issues.json`, and `issue-jobs.json` into page data."""
    return _fold_store_unlocked(folder, now=now)[0]


def _fold_issue_jobs_context_unlocked(folder, now=None):
    """Fold `records.jsonl` and `issues.json` to collect open code-linked issues and last 3 milestones per workstream."""
    return _fold_store_unlocked(folder, now=now)[1]


def page_data(store=None, now=None):
    """Build and return the Travelr page data dict without modifying `records.jsonl`."""
    with store_lock(travelr_dir(store)) as folder:
        return _page_data_unlocked(folder, now=now)


def job_context(repo, store=None, now=None, recent_days=DEFAULT_STALE_ISSUE_DAYS):
    """Return `(workstreams, initiatives, open_issues)` for a runner job of `repo` from one locked fold.

    Includes every known workstream of `repo` first, followed by workstreams of other
    repositories updated within the last `recent_days` days, plus up to 40 newest open issues
    of `repo` that have no workstream.
    """
    ref = now or store_lib.now_utc()
    cutoff = ref - timedelta(days=recent_days)
    with store_lock(travelr_dir(store)) as folder:
        data = _page_data_unlocked(folder, now=ref)
        _cfg, _tok, stored_issues_repos, _store_error = _fold_issue_context_unlocked(folder)

    own = []
    other = []
    linked_nums = set()
    for ws in data['workstreams']:
        for iss in ws.get('issues', ()):
            if iss.get('repo') == repo and type(iss.get('number')) is int:
                linked_nums.add(iss['number'])
        item = {
            'id': ws['id'],
            'title': ws['title'],
            'purpose': ws['purpose'],
            'stage': ws['stage'],
            'initiative': ws['initiative'],
        }
        if repo in ws.get('repos', ()):
            own.append(item)
        else:
            updated = store_lib.parse_time(ws.get('updatedAt'))
            if updated is not None and updated >= cutoff:
                other.append(item)

    initiatives = [{'id': item['id'], 'name': item['name']} for item in data['initiatives']]

    repo_store = stored_issues_repos.get(repo)
    raw_issues = repo_store.get('issues', []) if isinstance(repo_store, dict) else []
    candidates = [
        iss for iss in raw_issues
        if isinstance(iss, dict)
        and iss.get('state') == 'open'
        and type(iss.get('number')) is int
        and iss['number'] not in linked_nums
    ]
    candidates.sort(
        key=lambda iss: (_issue_sort_ts(iss.get('updatedAt')), iss['number']),
        reverse=True,
    )
    open_issues = [
        {'number': iss['number'], 'title': str(iss.get('title') or '')}
        for iss in candidates[:MAX_JOB_OPEN_ISSUES]
    ]
    return own + other, initiatives, open_issues


def workstream_sets(repo, store=None, now=None, recent_days=DEFAULT_STALE_ISSUE_DAYS):
    """Return `(known, recent_ids, repo_ids)` from one locked fold, for the saved list of the runner prompt.

    `known` maps each workstream id to the same item that `job_context` gives. `recent_ids` are the workstreams of
    every repository updated within the last `recent_days` days. `repo_ids` are the workstreams of `repo`.
    """
    ref = now or store_lib.now_utc()
    cutoff = ref - timedelta(days=recent_days)
    with store_lock(travelr_dir(store)) as folder:
        data = _page_data_unlocked(folder, now=ref)
    known, recent_ids, repo_ids = {}, [], []
    for ws in data['workstreams']:
        known[ws['id']] = {key: ws[key] for key in ('id', 'title', 'purpose', 'stage', 'initiative')}
        updated = store_lib.parse_time(ws.get('updatedAt'))
        if updated is not None and updated >= cutoff:
            recent_ids.append(ws['id'])
        if repo in ws.get('repos', ()):
            repo_ids.append(ws['id'])
    return known, recent_ids, repo_ids


def has_record(session_key, store=None):
    """True when `records.jsonl` already holds an accepted record for `session_key`."""
    with store_lock(travelr_dir(store)) as folder:
        for item in _read_jsonl(folder / RECORDS_FILE):
            existing_key = item.get('sessionKey') or (item.get('record') or {}).get('sessionKey')
            if existing_key == session_key:
                return True
        return False


def list_failed(store=None):
    """Return failed sessions from `failed.jsonl` sorted by `(endedAt, sessionKey)` without writing."""
    folder = travelr_dir(store)
    _refuse_symlink(folder)
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise StoreError(f'{folder}: store path must be a directory')
    raw_failed = _read_jsonl(folder / FAILED_FILE)
    if not raw_failed:
        return []
    accepted = set()
    for item in _read_jsonl(folder / RECORDS_FILE):
        existing_key = item.get('sessionKey') or (item.get('record') or {}).get('sessionKey')
        if isinstance(existing_key, str) and existing_key:
            accepted.add(existing_key)
    found = []
    for index, entry in enumerate(raw_failed, 1):
        session_key = entry.get('sessionKey')
        ended_at = entry.get('endedAt')
        if not isinstance(session_key, str) or not session_key or not isinstance(ended_at, str):
            raise StoreError(f'{folder / FAILED_FILE}:{index}: missing valid sessionKey or endedAt')
        if session_key in accepted:
            continue
        found.append({
            'sessionKey': session_key,
            'endedAt': ended_at,
            'repo': str(entry.get('repo') or ''),
            'rules': list(entry.get('rules') or []),
        })
    found.sort(key=lambda item: (item['endedAt'], item['sessionKey']))
    return found


def write_page(store=None, now=None):
    """Fold the store into `page.json` atomically (mode 0600) and return its path."""
    with store_lock(travelr_dir(store)) as folder:
        data = _page_data_unlocked(folder, now=now)
        path = folder / PAGE_FILE
        _write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')
        return path


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def _load_json_arg(file_path, label):
    try:
        raw = Path(file_path).read_text(encoding='utf-8')
    except OSError as error:
        raise StoreError(f'cannot read {label} {file_path}: {error.strerror or error}') from None
    try:
        return json.loads(raw)
    except ValueError as error:
        raise StoreError(f'invalid JSON in {label} {file_path}: {error}') from None


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check or store Travelr session records and build page.json.')
    sub = parser.add_subparsers(dest='command', required=True)

    check_p = sub.add_parser('check', help='Check one session record against its job input.')
    check_p.add_argument('record', help='Path to the session record JSON file.')
    check_p.add_argument('job', help='Path to the job input JSON file.')

    add_p = sub.add_parser('add', help='Check and append one session record to records.jsonl.')
    add_p.add_argument('record', help='Path to the session record JSON file.')
    add_p.add_argument('job', help='Path to the job input JSON file.')

    sub.add_parser('page', help='Fold the store into page.json and print its path.')

    args = parser.parse_args(argv)
    try:
        if args.command == 'check':
            record = _load_json_arg(args.record, 'record')
            job = _load_json_arg(args.job, 'job')
            rules = check_record(record, job)
            if rules:
                for rule in rules:
                    print(rule, file=sys.stderr)
                return 1
            print('ok')
            return 0
        if args.command == 'add':
            record = _load_json_arg(args.record, 'record')
            job = _load_json_arg(args.job, 'job')
            rules = add_record(record, job)
            if rules:
                for rule in rules:
                    print(rule, file=sys.stderr)
                return 1
            print(f'added {record["sessionKey"]}')
            return 0
        if args.command == 'page':
            path = write_page()
            print(path)
            return 0
    except (JobError, StoreError, StoreLockError, OSError, UnicodeError) as error:
        print(f'travelr_records: {error}', file=sys.stderr)
        return 2
    return 2


if __name__ == '__main__':
    sys.exit(main())

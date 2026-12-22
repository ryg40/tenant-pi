"""The counts of the badges on the Artifactr and Walkr links of the band: the artifacts that the signed-in user has not
opened yet, and the Walkr sessions that wait for the owner. Python 3 standard library only.

Artifactr: the seen marks of each user live in one file of the state folder of servr (SEEN_FILE, mode 0600), not in
the meta.json of an artifact, so each reader of the store keeps its record unchanged. The file also holds the rollout
time: the server writes it at its first start with this file, and an artifact created up to that time counts as
opened. A file that cannot be read starts a new rollout time, so the badge then starts at 0 again.

Walkr: the session records of the Compare and the Feedback roots, read directly with the reader of the event channel
(events.compare_sessions: no symlink, a size limit, a read again only when a record changes). The Walkr server gets no
request, so the count does not keep it awake, and the count holds also while it does not run. A session waits for the
owner by the rule of `rowPhase` in packages/walkr/src/compare.js, the "N waiting" count of the Walkr page.
"""
import datetime
import json
import os
from pathlib import Path
import secrets
import threading

import events

SEEN_FILE = 'artifactr-seen.json'
SEEN_VERSION = 1
# The largest seen file that a read takes.
SEEN_BYTES = 4 * 1024 * 1024


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def iso(moment):
    return moment.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_time(value):
    """A UTC datetime from an ISO 8601 text with a time zone, or None (the rule of artifactr_store.parse_time)."""
    if not isinstance(value, str):
        return None
    if value.endswith('Z'):
        value = value[:-1] + '+00:00'
    try:
        moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def artifact_label(count):
    return f'{count} artifact{"" if count == 1 else "s"} not opened'


def walkr_label(count):
    return f'{count} Walkr session{" waits" if count == 1 else "s wait"} for you'


# ---------------------------------------------------------------------------
# Artifactr: the seen marks
# ---------------------------------------------------------------------------
def unseen(items, rollout, seen):
    """The slugs of the artifacts of `items` (the meta of each artifact), in their order, that are not archived, were
    created after `rollout` (a datetime) and whose slug is not in `seen`. The one rule of the badge and of the mark
    "New" on the rows of the Artifactr list: the badge shows their count."""
    slugs = []
    for meta in items:
        created = parse_time(meta.get('createdAt'))
        if parse_time(meta.get('archivedAt')) is None and created is not None and created > rollout \
                and meta.get('slug') not in seen:
            slugs.append(meta.get('slug'))
    return slugs


class SeenMarks:
    """The seen marks of each user in the file `path`: {"version", "rolloutAt", "users": {user: [slug, ...]}}. One
    lock covers each read and write of this server; a write replaces the file in one step."""

    def __init__(self, path, clock=now_utc):
        self.path = Path(path)
        self.clock = clock
        self.lock = threading.Lock()

    def _read(self):
        """(rollout, users) of the file, or None when it is absent or not valid."""
        try:
            fd = os.open(self.path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0))
            with open(fd, 'rb') as handle:
                raw = handle.read(SEEN_BYTES + 1)
            data = json.loads(raw) if len(raw) <= SEEN_BYTES else None
        except (OSError, ValueError, RecursionError):
            return None
        if not isinstance(data, dict) or data.get('version') != SEEN_VERSION:
            return None
        rollout, users = parse_time(data.get('rolloutAt')), data.get('users')
        if rollout is None or not isinstance(users, dict) or not all(
                isinstance(slugs, list) and all(isinstance(slug, str) for slug in slugs) for slugs in users.values()):
            return None
        return rollout, {user: set(slugs) for user, slugs in users.items()}

    def _write(self, rollout, users):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = {'version': SEEN_VERSION, 'rolloutAt': iso(rollout),
                'users': {user: sorted(slugs) for user, slugs in sorted(users.items())}}
        scratch = self.path.with_name(f'.{self.path.name}-{secrets.token_hex(4)}')
        fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                handle.write(json.dumps(data, indent=2) + '\n')
            os.replace(scratch, self.path)
        except BaseException:
            try:
                os.unlink(scratch)
            except OSError:
                pass
            raise

    def _load(self):
        """The marks; a file that is absent or not valid is written new, with the rollout time now."""
        found = self._read()
        if found is None:
            found = (self.clock(), {})
            self._write(*found)
        return found

    def ensure(self):
        """Record the rollout time when the file does not exist yet (the server calls this at its start)."""
        with self.lock:
            self._load()

    def unseen(self, user, items):
        """The slugs of the artifacts of `items` that `user` has not opened (the rule of `unseen`)."""
        with self.lock:
            rollout, users = self._load()
        return unseen(items, rollout, users.get(user, set()))

    def mark(self, user, slug, items, store=None):
        """Mark a post-rollout artifact. Only a missing directory proves that an unrelated mark can go:
        a metadata read can skip an artifact temporarily. A failed directory read aborts the write."""
        with self.lock:
            rollout, users = self._load()
            if not any(meta.get('slug') == slug and (parse_time(meta.get('createdAt')) or rollout) > rollout
                       for meta in items):
                return
            before = users.get(user, set())
            after = before.intersection(os.listdir(store)) if store is not None else before.copy()
            after.add(slug)
            if after != before:
                users[user] = after
                self._write(rollout, users)


# ---------------------------------------------------------------------------
# Walkr: the sessions that wait for the owner
# ---------------------------------------------------------------------------
def number(value):
    return value if type(value) in (int, float) else 0


def compare_waiting(name, doc):
    """{'waiting': bool} of one Compare record, or None for a record that is not one: it waits while it is open."""
    if not isinstance(doc, dict) or doc.get('sessionId') != name:
        return None
    return {'waiting': doc.get('status') == 'open'}


def feedback_waiting(name, doc):
    """{'waiting': bool} of one Feedback record, or None for a record that is not one. It waits for the owner while
    it is open or partial, unless it waits for the agent: an answer that no agent read yet, an item that waits for
    its next round in a session with no outcome, or a pending Expand request (summary and pendingExpandsOf of
    packages/walkr/src/feedback-store.js). A Splice session (`relay`) with an outcome is closed, and with a pick
    (`choice`) it waits for the agent."""
    if not isinstance(doc, dict) or doc.get('sessionId') != name:
        return None
    relay = doc.get('relay')
    if doc.get('status') not in ('open', 'partial') or relay and doc.get('outcome') \
            or isinstance(relay, dict) and relay.get('choice'):
        return {'waiting': False}
    raw_items = doc.get('items')
    if raw_items is not None and not isinstance(raw_items, list):
        return None
    items = [item for item in (raw_items or []) if isinstance(item, dict)]
    open_items = {item['itemId']: item for item in items
                  if item.get('status') == 'open' and isinstance(item.get('itemId'), str)}
    if number(doc.get('lastResponseRevision')) > number(doc.get('receivedRevision')):
        return {'waiting': False}
    if not doc.get('outcome') and any(isinstance(item.get('response'), dict)
                                      and item['response'].get('decision') == 'another-round'
                                      for item in open_items.values()):
        return {'waiting': False}
    raw_expands = doc.get('expandRequests')
    if raw_expands is not None and not isinstance(raw_expands, list):
        return None
    for request in raw_expands or []:
        if not isinstance(request, dict) or request.get('status') != 'pending':
            continue
        item_id = request.get('itemId')
        if not isinstance(item_id, str):
            continue
        item = open_items.get(item_id)
        if item is None or 'response' not in item or item['response'] is not None:
            continue
        raw_options = item.get('options')
        if raw_options is not None and not isinstance(raw_options, list):
            return None
        options = {option['optionId']: option for option in (raw_options or [])
                   if isinstance(option, dict) and isinstance(option.get('optionId'), str)}
        raw_option_ids = request.get('optionIds')
        if raw_option_ids is not None and not isinstance(raw_option_ids, list):
            return None
        if any(options.get(ident, {}).get('expandable') and not options[ident].get('expanded')
               for ident in (raw_option_ids or []) if isinstance(ident, str)):
            return {'waiting': False}
    return {'waiting': True}


def walkr_roots(home=None):
    """(Compare root, Feedback root) of Walkr: the default roots, as the live Walkr server that servr starts uses
    them (walkr_front.child_env passes no root variable)."""
    base = Path.home() if home is None else Path(home)
    return base / '.local/.walkr/compare', base / '.local/.walkr/feedback'


class WalkrWaiting:
    """The count of the Walkr sessions that wait for the owner. `installed` says whether Walkr is installed; when it
    is not, there is no count. The last read of each root stays, so a record is read again only when it changes."""

    def __init__(self, roots=None, installed=lambda: True):
        self.roots = walkr_roots() if roots is None else tuple(Path(root) for root in roots)
        self.installed = installed
        self.lock = threading.Lock()
        self.known = ({}, {})

    def count(self):
        """The count, or None when Walkr is not installed."""
        if not self.installed():
            return None
        with self.lock:
            self.known = tuple(events.compare_sessions(root, known, facts)
                               for root, known, facts in zip(self.roots, self.known,
                                                             (compare_waiting, feedback_waiting)))
            return sum(1 for found in self.known for _, facts in found.values() if facts['waiting'])

"""Background Web Push watcher for servr: waiting panes and new owner-rail rows.

Runs only while Web Push is enabled (`SERVR_VAPID_PRIVATE_KEY` valid and `node` present) and at least one subscription
is stored; stops when the last subscription is removed (or dropped on 404/410) and on server stop with a bounded join,
cancelling any active sender child and starting no new endpoint send after stop.
Subscription changes and watcher lifecycle decisions are serialized under one lock; when a start is needed while an old
watcher or sender is still stopping, a pending start is recorded and launched when the old threads exit.

Two event sources share one poll thread, while HTTPS delivery runs off the poll loop on a dedicated sender thread with
a small bounded queue (`MAX_SEND_QUEUE`, at most one pending entry per pane):
1. Waiting panes: polls `herdr-chat-bridge list` every 10 seconds measured from poll start as a one-shot child process
   with a bounded timeout (does not open a chat WebSocket and does not count against the 4-socket pool). A `blocked`
   wait shorter than one poll interval (10 seconds) can be missed. Watches local panes (`machine` null and no `/` in
   `address`) and checked other-machine coordinator panes (`role == 'coordinator'`, `<machine>/t[0-9a-z]+`); other
   non-local panes stay out. Leader exit is observed without reaping (`waitid(..., WNOWAIT)`, or a one-shot kqueue
   `NOTE_EXIT` probe where `os.waitid` is missing, as on macOS), and the process group ID is signaled and cleared under
   one lock before the leader is reaped so a reused process group ID is never signaled.
   The first successful poll after start records the current state and pushes nothing. Each transition into `blocked`
   pushes once for that episode (`question`, `permission` or `auth` when the bridge reports `kind`, else `waiting`;
   remote coordinator pushes use `<machine> / <name>: <kind>`, and C-4 log lines accept checked `<machine>/t[0-9a-z]+`
   addresses); no repeat while it stays `blocked`, and a new episode after leaving `blocked`.
2. New owner rows: when `ownerRailUpstream` is configured, joins `rail_front.RailHub` as an internal observer (no own
   producer socket, no phone admission, no phone socket slot, never forwards an action). The snapshot at join records
   existing row keys and pushes nothing; the initial `rail-sync` wait is bounded (`RAIL_SYNC_TIMEOUT_SECONDS = 10.0`),
   and if no sync reply arrives in time, servr logs once and leaves owner-row alerts off for that connection. Seen row
   keys are capped at `MAX_SEEN_ROW_KEYS` (10,000), evicting least-recently-seen keys first; once more than 10,000
   distinct keys are seen in one server run, an evicted key can alert again if redrawn later.

Each bridge list that a poll reads also goes to the `on_list` callback (the open queue, queue_front.py), so that the
queue keeps its first-seen times while no page is open, with no child of its own.

Every push goes through the server's `PushService.send_push(kind, pane_name)` instance (reusing startup VAPID
derivation) and is rate-limited when each event's delivery starts (once per event, not per phone) to at most 1 push per
pane per 60 seconds and 20 pushes per hour in total; excess events are dropped and logged with a count. Python 3 standard
library only.
"""
from collections import OrderedDict, deque
import contextlib
import os
import re
import select
import subprocess
import threading
import time

import artifactr_store as store_lib
import chat_front
import push_front
import rail_front

POLL_INTERVAL_SECONDS = 10.0
RAIL_SYNC_TIMEOUT_SECONDS = 10.0
PER_PANE_COOLDOWN_SECONDS = 60.0
HOURLY_LIMIT = 20
HOURLY_WINDOW_SECONDS = 3600.0
JOIN_TIMEOUT_SECONDS = chat_front.KILL_SECONDS + 1.5
MAX_RAIL_EVENTS = 256
MAX_SEND_QUEUE = 32
MAX_SEEN_ROW_KEYS = 10000
BRIDGE_LIST_FIELDS = ('address', 'name', 'machine', 'role', 'state', 'kind')
OPEN_ROW_ACTIONS = frozenset(('choose', 'other', 'confirm'))
LOG_ADDRESS_RE = re.compile(r'(?=.{1,128}\Z)(?:[a-z0-9][a-z0-9-]{0,31}/)?t[0-9a-z]+', re.ASCII)
LOG_ERROR_RE = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,39}', re.ASCII)
LOG_REASONS = frozenset((
    'rate limit',
    'queue full',
    'watcher stopped',
    'push off',
    'no subscription',
    'cancelled',
))


def _log_address(address):
    if isinstance(address, str) and LOG_ADDRESS_RE.fullmatch(address):
        return address
    return '?'


def _log_kind(kind):
    if isinstance(kind, str) and kind in push_front.PUSH_KINDS:
        return kind
    return '?'


def _log_reason(reason):
    if isinstance(reason, str) and reason in LOG_REASONS:
        return reason
    return 'unknown'


def _log_error_word(error):
    if isinstance(error, str) and LOG_ERROR_RE.fullmatch(error):
        return error
    return 'failed'


def _format_queued(address, kind):
    addr = _log_address(address)
    clean_kind = _log_kind(kind)
    if clean_kind == 'owner row':
        return f'push: {addr} owner row, queued'
    return f'push: {addr} blocked ({clean_kind}), queued'


def _format_send_result(address, kind, outcome):
    addr = _log_address(address)
    clean_kind = _log_kind(kind)
    sent = outcome.get('sent', 0)
    failed = outcome.get('failed', 0)
    dropped = outcome.get('dropped', 0)
    sent = sent if type(sent) is int else 0
    failed = failed if type(failed) is int else 0
    dropped = dropped if type(dropped) is int else 0
    line = f'push: {addr} {clean_kind}: sent {sent}, failed {failed}, dropped {dropped}'
    details = []
    results = outcome.get('results')
    if isinstance(results, list):
        for idx, entry in enumerate(results, 1):
            if not isinstance(entry, dict) or entry.get('ok') or entry.get('dropped'):
                continue
            status = entry.get('status')
            if type(status) is int and 100 <= status <= 999:
                detail = f'status {status}'
            else:
                detail = _log_error_word(entry.get('error'))
            details.append(f'#{idx} {detail}')
    if details:
        line += f' ({", ".join(details)})'
    return line


def blocked_kind_of(terminal):
    """Map an optional bridge `kind` field to a push kind: `question`, `permission` or `auth`, else `waiting`."""
    kind = terminal.get('kind') if isinstance(terminal, dict) else None
    if isinstance(kind, str) and kind in push_front.BLOCKED_KINDS:
        return kind
    return 'waiting'


def parse_bridge_list(raw, code):
    """Parse `herdr-chat-bridge list` stdout and exit code into `('ok', panes)` or `('err', [])`.

    Reads only `address`, `name`, `machine`, `role`, `state` and optional `kind`, and keeps local panes of this host
    plus checked remote coordinator panes (`role == 'coordinator'`).
    """
    status, payload = chat_front.parse_terminal_list(raw, code)
    if status != 'ok':
        return 'err', []
    return 'ok', bridge_panes(payload)


def bridge_panes(terminals):
    """The watched panes of a parsed bridge list (see parse_bridge_list)."""
    panes = []
    for terminal in terminals:
        if chat_front.is_local_terminal(terminal):
            address = terminal.get('address')
            if not isinstance(address, str) or not address:
                continue
            raw_name = terminal.get('name')
            pane_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else address
        elif chat_front.is_remote_coordinator(terminal):
            address = terminal['address']
            machine = terminal['machine']
            raw_name = terminal.get('name')
            short_name = store_lib.clean_title(raw_name, limit=80) if isinstance(raw_name, str) else ''
            if not short_name:
                short_name = address.split('/', 1)[1]
            pane_name = f'{machine} / {short_name}'
        else:
            continue
        state = terminal.get('state') if isinstance(terminal.get('state'), str) else None
        panes.append({
            'address': address,
            'name': pane_name,
            'state': state,
            'kind': blocked_kind_of(terminal),
        })
    return panes


def _apply_components(comp_map, components, *, replace):
    updated = {} if replace else dict(comp_map)
    has_root_update = False
    if isinstance(components, list):
        for comp in components:
            if isinstance(comp, dict) and isinstance(comp.get('id'), str):
                cid = comp['id']
                updated[cid] = comp
                if cid == 'root':
                    has_root_update = True
    reachable = rail_front._reachable_ids(updated)
    if replace or has_root_update:
        updated = {cid: updated[cid] for cid in reachable}
    return updated


def _coordinator_pane_name(address, comp_map, pane_names=None):
    hdr = comp_map.get('hdr_coord')
    if isinstance(hdr, dict) and isinstance(hdr.get('text'), str):
        text = hdr['text'].strip()
        if text:
            suffix = f' \u00b7 {address}'
            if text.endswith(suffix):
                prefix = text[:-len(suffix)].strip()
                if prefix:
                    return prefix
            elif ' \u00b7 ' in text:
                prefix = text.split(' \u00b7 ', 1)[0].strip()
                if prefix:
                    return prefix
            else:
                return text
    if pane_names and address in pane_names:
        return pane_names[address]
    return address


def extract_owner_rows(surface_id, comp_map, pane_names=None):
    """Extract `(address, pane_name, row_keys)` for reachable open rows of an `owner-tasks:*` surface.

    Uses `walkr_draftKey` on reachable `TextField` components when present (the producer's stable row identity across
    redraws and revisions) and falls back to `(targetRevision, targetLabel)` from open-row Buttons (`choose`, `other`,
    `confirm`) for synthetic surfaces without `walkr_draftKey`.
    """
    if not isinstance(surface_id, str) or not surface_id.startswith(rail_front.SURFACE_PREFIX):
        return None, None, []
    address = surface_id[len(rail_front.SURFACE_PREFIX):]
    if not address:
        return None, None, []
    pane_name = _coordinator_pane_name(address, comp_map, pane_names=pane_names)
    reachable = rail_front._reachable_ids(comp_map)
    keys = []
    seen = set()
    labels_with_draft = set()

    for cid, comp in comp_map.items():
        if cid not in reachable or not isinstance(comp, dict) or comp.get('component') != 'TextField':
            continue
        meta = comp.get('@metadata')
        ext = meta.get('extensions') if isinstance(meta, dict) else None
        draft_key = ext.get('walkr_draftKey') if isinstance(ext, dict) else None
        if isinstance(draft_key, str) and draft_key:
            key = f'{surface_id}\x00draft\x00{draft_key}'
            if key not in seen:
                seen.add(key)
                keys.append(key)
            if cid.startswith('other_'):
                labels_with_draft.add(cid[len('other_'):])

    for cid, comp in comp_map.items():
        if cid not in reachable or not isinstance(comp, dict) or comp.get('component') != 'Button':
            continue
        action = comp.get('action')
        event = action.get('event') if isinstance(action, dict) else None
        if not isinstance(event, dict) or event.get('name') not in OPEN_ROW_ACTIONS:
            continue
        ctx = event.get('context')
        if not isinstance(ctx, dict):
            continue
        label = ctx.get('targetLabel')
        if not isinstance(label, str) or not label or label in labels_with_draft:
            continue
        rev = ctx.get('targetRevision') if isinstance(ctx.get('targetRevision'), str) else ''
        key = f'{surface_id}\x00row\x00{rev}\x00{label}'
        if key not in seen:
            seen.add(key)
            keys.append(key)

    return address, pane_name, keys


class _RailObserver:
    """Internal RailHub member owned by PushWatcher: receives frames non-blockingly, never forwards actions."""

    def __init__(self, watcher):
        self._watcher = watcher

    def on_snapshot(self, snapshot, *, synced):
        self._watcher._enqueue_rail('snapshot', (snapshot, synced))

    def on_reset(self, *, connected=False):
        self._watcher._enqueue_rail('reset', bool(connected))

    def on_frame(self, payload):
        self._watcher._enqueue_rail('frame', payload)

    def on_synced(self):
        self._watcher._enqueue_rail('synced', None)

    def wake(self):
        self._watcher._wake()


class PushWatcher:
    """Background watcher (one poll thread and one off-loop sender thread) for waiting panes and owner rows."""

    def __init__(self, push_service, rail_hub=None, log=None, *,
                 poll_interval=POLL_INTERVAL_SECONDS,
                 rail_sync_timeout=RAIL_SYNC_TIMEOUT_SECONDS,
                 pane_cooldown=PER_PANE_COOLDOWN_SECONDS,
                 hourly_limit=HOURLY_LIMIT,
                 hourly_window=HOURLY_WINDOW_SECONDS,
                 clock=time.monotonic,
                 on_list=None):
        self._push = push_service
        # Called with each parsed bridge list that a poll reads (the open queue, queue_front.py); it must not block.
        self._on_list = on_list
        self._rail = rail_hub
        self._log = log or (lambda _msg: None)
        self._poll_interval = poll_interval
        self._rail_sync_timeout = rail_sync_timeout
        self._pane_cooldown = pane_cooldown
        self._hourly_limit = hourly_limit
        self._hourly_window = hourly_window
        self._clock = clock
        self._cond = threading.Condition()
        self._stopped = False
        self._want_running = False
        self._pending_start = False
        self._thread = None
        self._sender_thread = None
        self._bridge_cancel = None
        self._sender_cancel = None
        self._rail_events = deque()
        self._rail_drop_logged = False
        self._send_queue = OrderedDict()
        self._sending = False
        self._seen_row_keys = OrderedDict()
        self._pane_sent_at = {}
        self._hourly_sent = deque()
        self._dropped_total = 0

    def running(self):
        with self._cond:
            return (self._want_running
                    and self._thread is not None and self._thread.is_alive()
                    and self._sender_thread is not None and self._sender_thread.is_alive())

    def sender_idle(self):
        with self._cond:
            return not self._send_queue and not self._sending

    @property
    def dropped_count(self):
        with self._cond:
            return self._dropped_total

    def _wake(self):
        with self._cond:
            self._cond.notify_all()

    def _enqueue_rail(self, kind, payload):
        with self._cond:
            if not self._want_running or self._stopped:
                return
            if len(self._rail_events) >= MAX_RAIL_EVENTS:
                dropped = False
                for idx, (ev_kind, _) in enumerate(self._rail_events):
                    if ev_kind == 'frame':
                        del self._rail_events[idx]
                        dropped = True
                        break
                if not dropped:
                    self._rail_events.popleft()
                if not self._rail_drop_logged:
                    self._rail_drop_logged = True
                    self._log('push: owner-rail watcher queue overflow; dropped oldest frame')
            self._rail_events.append((kind, payload))
            self._cond.notify_all()

    def _pop_one_rail_event(self):
        with self._cond:
            if not self._rail_events:
                return None
            return self._rail_events.popleft()

    def _cancel_active_locked(self):
        if self._bridge_cancel is not None:
            self._bridge_cancel.cancel()
        if self._sender_cancel is not None:
            self._sender_cancel.cancel()

    def _live_threads_locked(self):
        return [t for t in (self._thread, self._sender_thread) if t is not None]

    def _start_locked(self):
        self._pending_start = False
        self._want_running = True
        self._rail_events.clear()
        self._rail_drop_logged = False
        self._send_queue.clear()
        self._sending = False
        bridge_cancel = push_front.CancelScope()
        sender_cancel = push_front.CancelScope()
        self._bridge_cancel = bridge_cancel
        self._sender_cancel = sender_cancel
        watcher_thread = threading.Thread(target=self._run, name='servr-push-watcher', daemon=True)
        sender_thread = threading.Thread(target=self._run_sender, args=(sender_cancel,), name='servr-push-sender', daemon=True)
        self._thread = watcher_thread
        self._sender_thread = sender_thread
        try:
            watcher_thread.start()
        except BaseException:
            self._thread = None
            self._sender_thread = None
            self._bridge_cancel = None
            self._sender_cancel = None
            self._want_running = False
            self._cond.notify_all()
            raise
        try:
            sender_thread.start()
        except BaseException:
            self._sender_thread = None
            self._want_running = False
            bridge_cancel.cancel()
            sender_cancel.cancel()
            self._cond.notify_all()
            raise
        self._cond.notify_all()

    def _drain_send_queue_locked(self):
        if not self._send_queue:
            return []
        keys = list(self._send_queue.keys())
        self._send_queue.clear()
        return keys

    def _log_not_sent(self, pane_keys, reason):
        clean_reason = _log_reason(reason)
        for pane_key in pane_keys:
            self._log(f'push: {_log_address(pane_key)} not sent: {clean_reason}')

    def _finish_thread_locked(self, attr):
        cleared = []
        if getattr(self, attr) is threading.current_thread():
            setattr(self, attr, None)
        if self._thread is None and self._sender_thread is None:
            self._rail_events.clear()
            cleared = self._drain_send_queue_locked()
            self._sending = False
            if self._pending_start and not self._stopped:
                if self._push.enabled() and self._push.has_subscriptions():
                    self._start_locked()
                    return cleared
                self._pending_start = False
            self._bridge_cancel = None
            self._sender_cancel = None
            self._want_running = False
        else:
            # Stop the peer thread so the pair always tears down together before any pending restart.
            self._want_running = False
            cleared = self._drain_send_queue_locked()
            self._cancel_active_locked()
        self._cond.notify_all()
        return cleared

    def _should_continue(self):
        with self._cond:
            if self._stopped or not self._want_running:
                return False
        if not self._push.enabled():
            with self._cond:
                self._want_running = False
                self._pending_start = False
                cleared = self._drain_send_queue_locked()
                self._cancel_active_locked()
                self._cond.notify_all()
            self._log_not_sent(cleared, 'push off')
            return False
        return True

    def sync(self, _count=None):
        """Start the watcher when push is enabled and at least one subscription exists; stop it otherwise.

        Serializes subscription checks with watcher state under `self._cond`. If an old watcher or sender thread is
        still stopping when push should run, records a pending start so the last exiting thread launches the new run.
        """
        # Resolve cached VAPID key outside self._cond so startup node derivation never runs under the lock.
        self._push.vapid_keys()
        deadline = time.monotonic() + JOIN_TIMEOUT_SECONDS
        while True:
            cleared = []
            clear_reason = None
            with self._cond:
                if self._stopped:
                    should_run = False
                    clear_reason = 'watcher stopped'
                elif not self._push.enabled():
                    should_run = False
                    clear_reason = 'push off'
                elif not self._push.has_subscriptions():
                    should_run = False
                    clear_reason = 'no subscription'
                else:
                    should_run = True
                live = self._live_threads_locked()
                if not should_run:
                    self._want_running = False
                    self._pending_start = False
                    cleared = self._drain_send_queue_locked()
                    self._cancel_active_locked()
                    self._cond.notify_all()
                    to_join = [t for t in live if t is not threading.current_thread()]
                elif live and self._want_running and self._thread is not None and self._sender_thread is not None:
                    return True
                elif not live:
                    self._start_locked()
                    return True
                else:
                    self._want_running = False
                    self._pending_start = True
                    self._cancel_active_locked()
                    self._cond.notify_all()
                    to_join = [t for t in live if t is not threading.current_thread()]
                    if not to_join:
                        return False
            if cleared:
                self._log_not_sent(cleared, clear_reason)
            if not should_run and not to_join:
                return False
            if deadline - time.monotonic() <= 0:
                return False
            for thread in to_join:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                thread.join(timeout=rem)
            if not should_run:
                return False
            if any(t.is_alive() for t in to_join):
                return False

    def stop(self):
        """Stop the watcher permanently on server shutdown with a bounded join."""
        with self._cond:
            self._stopped = True
            self._want_running = False
            self._pending_start = False
            cleared = self._drain_send_queue_locked()
            self._cancel_active_locked()
            self._cond.notify_all()
            to_join = [t for t in self._live_threads_locked() if t is not threading.current_thread()]
        self._log_not_sent(cleared, 'watcher stopped')
        deadline = time.monotonic() + JOIN_TIMEOUT_SECONDS
        for thread in to_join:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            thread.join(timeout=rem)

    def _remember_row_key(self, key):
        """Record one seen owner-row key (capped at MAX_SEEN_ROW_KEYS, evicting least-recently-seen first).

        Returns True when `key` was not in the bounded set. After more than MAX_SEEN_ROW_KEYS distinct keys are seen
        in one server run, an evicted key can alert again if redrawn later.
        """
        if key in self._seen_row_keys:
            self._seen_row_keys.move_to_end(key)
            return False
        if len(self._seen_row_keys) >= MAX_SEEN_ROW_KEYS:
            self._seen_row_keys.popitem(last=False)
        self._seen_row_keys[key] = True
        return True

    def _allow_push(self, pane_key, now):
        cutoff_hour = now - self._hourly_window
        while self._hourly_sent and self._hourly_sent[0] <= cutoff_hour:
            self._hourly_sent.popleft()
        cutoff_pane = now - self._pane_cooldown
        stale = [key for key, sent_at in self._pane_sent_at.items() if sent_at <= cutoff_pane]
        for key in stale:
            del self._pane_sent_at[key]
        if pane_key in self._pane_sent_at:
            return False
        if len(self._hourly_sent) >= self._hourly_limit:
            return False
        self._pane_sent_at[pane_key] = now
        self._hourly_sent.append(now)
        return True

    def _enqueue_pushes(self, items):
        if not items:
            return
        dropped_queue = 0
        total_dropped = 0
        queued = []
        not_sent_keys = []
        not_sent_reason = None
        with self._cond:
            if self._stopped or not self._want_running:
                not_sent_keys = list(dict.fromkeys(pane_key for _kind, _pane_name, pane_key in items))
                not_sent_reason = 'watcher stopped'
            else:
                dropped_keys = {}
                for kind, pane_name, pane_key in items:
                    if pane_key in self._send_queue:
                        self._send_queue[pane_key] = (kind, pane_name)
                        continue
                    if len(self._send_queue) >= MAX_SEND_QUEUE:
                        dropped_queue += 1
                        self._dropped_total += 1
                        total_dropped = self._dropped_total
                        dropped_keys[pane_key] = None
                        continue
                    self._send_queue[pane_key] = (kind, pane_name)
                    queued.append((pane_key, kind))
                if dropped_keys:
                    not_sent_keys = list(dropped_keys)
                    not_sent_reason = 'queue full'
                if self._send_queue:
                    self._cond.notify_all()
        for pane_key, kind in queued:
            self._log(_format_queued(pane_key, kind))
        if not_sent_keys:
            self._log_not_sent(not_sent_keys, not_sent_reason)
        if dropped_queue:
            self._log(f'push: send queue full; dropped {dropped_queue} (total {total_dropped})')

    def _run_sender(self, cancel):
        try:
            while True:
                dropped_total = None
                with self._cond:
                    while self._want_running and not self._stopped and not self._send_queue:
                        self._cond.wait()
                    if self._stopped or not self._want_running or cancel.is_cancelled():
                        return
                    pane_key, (kind, pane_name) = self._send_queue.popitem(last=False)
                    now = self._clock()
                    if not self._allow_push(pane_key, now):
                        self._dropped_total += 1
                        dropped_total = self._dropped_total
                        if not self._send_queue:
                            self._cond.notify_all()
                    else:
                        self._sending = True
                if dropped_total is not None:
                    self._log(f'push: {_log_address(pane_key)} not sent: rate limit (total {dropped_total})')
                    continue
                outcome = None
                try:
                    kwargs = {}
                    if push_front._accepts_kwarg(self._push.send_push, 'cancel'):
                        kwargs['cancel'] = cancel
                    if push_front._accepts_kwarg(self._push.send_push, 'pane_key'):
                        kwargs['pane_key'] = pane_key
                    outcome = self._push.send_push(kind, pane_name, **kwargs)
                    if isinstance(outcome, dict):
                        reason = outcome.get('reason')
                        if reason is None and outcome.get('disabled'):
                            reason = 'push off'
                        if reason is not None:
                            self._log(f'push: {_log_address(pane_key)} not sent: {_log_reason(reason)}')
                        else:
                            self._log(_format_send_result(pane_key, kind, outcome))
                except Exception as error:
                    self._log(f'push: send error: {type(error).__name__}')
                finally:
                    cleared = []
                    with self._cond:
                        self._sending = False
                        if outcome is not None and outcome.get('disabled'):
                            self._want_running = False
                            self._pending_start = False
                            cleared = self._drain_send_queue_locked()
                            self._cancel_active_locked()
                        self._cond.notify_all()
                    self._log_not_sent(cleared, 'push off')
        except Exception as error:
            self._log(f'push: sender error: {type(error).__name__}')
        finally:
            with self._cond:
                cleared = self._finish_thread_locked('_sender_thread')
            self._log_not_sent(cleared, 'watcher stopped')

    def _run_bridge_list(self, path):
        with self._cond:
            if self._stopped or not self._want_running:
                return 'err', []
            if self._bridge_cancel is None or self._bridge_cancel.is_cancelled():
                self._bridge_cancel = push_front.CancelScope()
            cancel = self._bridge_cancel
        if cancel.is_cancelled():
            return 'err', []
        try:
            child = subprocess.Popen(
                [path, 'list'],
                env=chat_front.child_env(),
                bufsize=0,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return 'err', []
        if not cancel.register(child):
            with contextlib.suppress(OSError):
                child.stdout.close()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                child.wait(chat_front.KILL_SECONDS)
            return 'err', []
        pidfd = None
        if hasattr(os, 'pidfd_open'):
            with contextlib.suppress(OSError):
                pidfd = os.pidfd_open(child.pid)
        output, data, end = child.stdout, bytearray(), time.monotonic() + chat_front.LIST_SECONDS
        kill_group = True
        parse_result = False
        try:
            while len(data) <= chat_front.LINE_BYTES:
                if cancel.is_cancelled():
                    break
                with self._cond:
                    if self._stopped or not self._want_running:
                        break
                wait = min(end - time.monotonic(), chat_front.TURN_SECONDS)
                if wait <= 0:
                    break
                exited = push_front.leader_exited(child)
                if output.closed and exited:
                    kill_group = False
                    parse_result = True
                    break
                if output.closed:
                    push_front.wait_leader_unreaped(child, pidfd, wait)
                elif select.select([output], [], [], wait)[0]:
                    chunk = os.read(output.fileno(), chat_front.READ_BYTES)
                    data += chunk
                    if not chunk:
                        output.close()
                elif exited:
                    # Leader exited while a descendant still holds stdout open; close pipe, kill group, then reap.
                    output.close()
                    parse_result = True
                    break
        finally:
            if pidfd is not None:
                with contextlib.suppress(OSError):
                    os.close(pidfd)
            cancel.retire(child, kill_group=kill_group)
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                child.wait(chat_front.KILL_SECONDS)
            with contextlib.suppress(OSError):
                output.close()
        if not parse_result or child.returncode is None:
            return 'err', []
        status, terminals = chat_front.parse_terminal_list(bytes(data), child.returncode)
        if status != 'ok':
            return 'err', []
        if self._on_list is not None:
            try:
                self._on_list(terminals)
            except Exception as error:  # the queue must not stop the push watcher
                self._log(f'push: list observer error: {type(error).__name__}')
        return 'ok', bridge_panes(terminals)

    def _poll_bridge(self, pane_states, pane_names, pane_seeded):
        path = chat_front.program()
        if path is None:
            return pane_seeded
        status, panes = self._run_bridge_list(path)
        if status != 'ok':
            return pane_seeded
        pane_names.clear()
        for pane in panes:
            pane_names[pane['address']] = pane['name']
        if not pane_seeded:
            pane_states.clear()
            for pane in panes:
                pane_states[pane['address']] = pane['state']
            return True
        current_addrs = set()
        to_push = []
        for pane in panes:
            addr = pane['address']
            state = pane['state']
            current_addrs.add(addr)
            if state == 'blocked' and pane_states.get(addr) != 'blocked':
                to_push.append((pane['kind'], pane['name'], addr))
            pane_states[addr] = state
        for old_addr in list(pane_states):
            if old_addr not in current_addrs:
                del pane_states[old_addr]
        if to_push:
            self._enqueue_pushes(to_push)
        return True

    def _handle_rail_event(self, kind, payload, rail_surfaces, rail_seeded, sync_deadline, sync_timed_out, pane_names):
        if kind == 'snapshot':
            snapshot, synced = payload
            rail_surfaces.clear()
            for sid, comps in snapshot.items():
                if isinstance(sid, str) and sid.startswith(rail_front.SURFACE_PREFIX):
                    rail_surfaces[sid] = dict(comps)
                    _, _, keys = extract_owner_rows(sid, rail_surfaces[sid], pane_names)
                    for key in keys:
                        self._remember_row_key(key)
            if synced:
                return True, None, False
            if rail_seeded:
                return True, None, False
            return False, self._clock() + self._rail_sync_timeout, False
        if kind == 'reset':
            rail_surfaces.clear()
            connected = bool(payload)
            if connected and not rail_seeded:
                return False, self._clock() + self._rail_sync_timeout, False
            return rail_seeded, None, False
        if kind == 'synced':
            if sync_timed_out:
                return rail_seeded, None, True
            return True, None, False
        if kind != 'frame':
            return rail_seeded, sync_deadline, sync_timed_out
        try:
            items = rail_front._iter_json_messages(payload)
        except (UnicodeDecodeError, ValueError, RecursionError):
            return rail_seeded, sync_deadline, sync_timed_out
        touched = []
        touched_set = set()
        for msg, _raw in items:
            if not isinstance(msg, dict):
                continue
            create = msg.get('createSurface')
            delete = msg.get('deleteSurface')
            update = msg.get('updateComponents')
            if isinstance(create, dict):
                sid = create.get('surfaceId')
                if isinstance(sid, str) and sid.startswith(rail_front.SURFACE_PREFIX):
                    rail_surfaces[sid] = _apply_components({}, create.get('components'), replace=True)
                    if sid not in touched_set:
                        touched_set.add(sid)
                        touched.append(sid)
            elif isinstance(delete, dict):
                sid = delete.get('surfaceId')
                if isinstance(sid, str):
                    rail_surfaces.pop(sid, None)
            elif isinstance(update, dict):
                sid = update.get('surfaceId')
                if isinstance(sid, str) and sid in rail_surfaces:
                    rail_surfaces[sid] = _apply_components(rail_surfaces[sid], update.get('components'), replace=False)
                    if sid not in touched_set:
                        touched_set.add(sid)
                        touched.append(sid)
        to_push = []
        for sid in touched:
            if sid not in rail_surfaces:
                continue
            address, pane_name, keys = extract_owner_rows(sid, rail_surfaces[sid], pane_names)
            for key in keys:
                if self._remember_row_key(key) and rail_seeded:
                    to_push.append(('owner row', pane_name, address))
        if to_push:
            self._enqueue_pushes(to_push)
        return rail_seeded, sync_deadline, sync_timed_out

    def _run(self):
        observer = None
        pane_states = {}
        pane_names = {}
        pane_seeded = False
        rail_surfaces = {}
        rail_seeded = False
        sync_deadline = None
        sync_timed_out = False
        started = False
        try:
            started = True
            self._log('push: watcher started')
            if self._rail is not None:
                observer = _RailObserver(self)
                if not self._rail.join_internal(observer):
                    observer = None
            next_poll = self._clock()
            while self._should_continue():
                if observer is not None and self._rail is not None and self._rail.deadline is not None:
                    self._rail.leave_internal(observer)
                    observer = None
                now = self._clock()
                if now >= next_poll:
                    poll_started = now
                    pane_seeded = self._poll_bridge(pane_states, pane_names, pane_seeded)
                    next_poll = poll_started + self._poll_interval
                    continue
                if not rail_seeded and sync_deadline is not None and not sync_timed_out and now >= sync_deadline:
                    sync_timed_out = True
                    sync_deadline = None
                    self._log('push: owner-rail sync timed out; owner-row alerts stay off for this connection')
                event = self._pop_one_rail_event()
                if event is not None:
                    ev_kind, ev_payload = event
                    rail_seeded, sync_deadline, sync_timed_out = self._handle_rail_event(
                        ev_kind, ev_payload, rail_surfaces, rail_seeded, sync_deadline, sync_timed_out, pane_names,
                    )
                    continue
                now = self._clock()
                if now >= next_poll:
                    continue
                wait = min(max(0.0, next_poll - now), self._poll_interval)
                if not rail_seeded and sync_deadline is not None and not sync_timed_out:
                    wait = min(wait, max(0.0, sync_deadline - now))
                with self._cond:
                    if self._want_running and not self._stopped and not self._rail_events:
                        self._cond.wait(timeout=wait)
        except Exception as error:
            self._log(f'push: watcher error: {type(error).__name__}')
        finally:
            if observer is not None and self._rail is not None:
                self._rail.leave_internal(observer)
            with self._cond:
                self._cancel_active_locked()
                cleared = self._finish_thread_locked('_thread')
            self._log_not_sent(cleared, 'watcher stopped')
            if started:
                self._log('push: watcher stopped')

"""The open queue of Chatr: the items that wait for the owner, oldest first, for the phone pages.

An item is one of:
- a pane: a local pane, or a checked coordinator of another machine, in the state `blocked` (each `kind`: `question`,
  `permission`, `auth` or none, because each of them waits for the owner). One item for each blocked episode.
- a rail row: an open row of an `owner-tasks:*` surface of the owner rail (a Decide or Do card): an `open_text_<label>`
  child of the `left` column.

No source gives the start time of an item: the bridge list has no time field, and an A2UI surface has none. So the
queue gives each item the time at which servr first saw it. The items of the first look at a source (after the queue
starts) all get the start time of the queue, so their order is the order of the page.

The order: the oldest first; for the same time, the order of the inbox page, top first. The rail slot is at the top of
the inbox, so the rail rows come first, by surface and then in the order of `left` (row A before row D); then the panes
in the order of the inbox list (chat_front.inbox_terminals). The server computes it, and not the page: only the server
sees both sources all the time, also while no page is open, so only it knows which item came first.

The queue runs while a page listens on `GET /chat/queue` (a text/event-stream), or while Web Push is on and a
subscription exists (then the tap on a notification opens the oldest item with true times). While a page listens, it
reads the bridge list each POLL_SECONDS through chat_front.Terminals (its cache and its one child at a time); else the
push watcher gives it each list that it reads (push_watcher.PushWatcher on_list), with no child of its own. A list of
the push watcher can have started before the last list of the queue: the queue ignores it while a page listens, and up
to LIST_LIFE_SECONDS after a list of its own. It joins rail_front.RailHub as an internal member: no producer socket of
its own, no phone slot, and it never sends an action. When the upstream of the rail drops or connects again after a
sync, the rows of before keep their place and their times until the next sync, for at most RAIL_HOLD_SECONDS.

A move of the phone from one page to the next closes the stream of the old page before the new page opens its own.
So the run stays IDLE_GRACE_SECONDS after the last page and the push leave: the first-seen times survive a page
change. A run that ends forgets the times of both sources, so the next run starts both from its own start time. One
thread does the work of all runs, so no two threads read the bridge list or join the rail at the same time.
Python 3 standard library only.
"""
from collections import OrderedDict
import json
import select
import socket
import threading
import time

import chat_front
import events
import push_watcher
import rail_front

PATH = '/chat/queue'
POLL_SECONDS = 3.0
# The time that the first answer of a page waits for the first look at the owner rail.
RAIL_READY_SECONDS = 5.0
LISTENERS = 8
# The run stays this long after the last page leaves (and push is off): a page change does not end it. A phone over a
# relayed tailnet can take more than the 5 seconds of the rail hub (rail_front.IDLE_CLOSE_SECONDS) to load the next
# page; during the grace the run reads no bridge list.
IDLE_GRACE_SECONDS = 15.0
MAX_RAIL_TIMES = 512
# The longest life of one bridge list child: its read wait and two kill waits.
LIST_LIFE_SECONDS = chat_front.LIST_SECONDS + 2 * chat_front.KILL_SECONDS
JOIN_SECONDS = LIST_LIFE_SECONDS
# The longest wait for a sync of the rail upstream after a drop or a reconnect: the bound of the first sync wait of the
# push watcher.
RAIL_HOLD_SECONDS = push_watcher.RAIL_SYNC_TIMEOUT_SECONDS
# A stream looks this often for a client that closed its socket, so that a page that leaves frees its place at once
# and not only at a failed write.
GONE_CHECK_SECONDS = 1.0
OPEN_ROW_PREFIX = 'open_text_'


def _millis(seconds):
    return int(seconds * 1000)


def pane_href(terminal):
    """The page of a waiting pane: its thread when it has a chat, else its screen page (local panes only), else the
    inbox."""
    address = terminal.get('address')
    if not isinstance(address, str) or chat_front.PAGE_PATH.fullmatch(chat_front.PAGE_PREFIX + address) is None:
        return chat_front.LIST_PATH
    if terminal.get('chat') in ('record', 'guessed'):
        return chat_front.PAGE_PREFIX + address
    if chat_front.is_local_terminal(terminal):
        return chat_front.SCREEN_PAGE_PREFIX + address
    return chat_front.LIST_PATH


def blocked_panes(terminals):
    """The blocked panes of a parsed bridge list, in the order of the inbox page: `[(address, kind, href)]`."""
    panes = []
    for terminal in chat_front.inbox_terminals(terminals):
        address = terminal.get('address')
        if terminal.get('state') != 'blocked' or not isinstance(address, str) or not address:
            continue
        kind = terminal.get('kind')
        panes.append((address, kind if kind in ('question', 'permission', 'auth') else None, pane_href(terminal)))
    return panes


def open_rows(components):
    """The open rows of one owner-rail surface (its component map), in the order of `left`: `[(label, draft_key)]`.
    `draft_key` is the `walkr_draftKey` of the row's `other_<label>` field, or None (a row that is still written has no
    field)."""
    reachable = rail_front._reachable_ids(components)
    left = components.get('left')
    children = left.get('children') if isinstance(left, dict) and 'left' in reachable else None
    rows = []
    for cid in children if isinstance(children, list) else ():
        if not isinstance(cid, str) or not cid.startswith(OPEN_ROW_PREFIX) or cid not in reachable:
            continue
        label = cid[len(OPEN_ROW_PREFIX):]
        if not label:
            continue
        field = components.get(f'other_{label}')
        meta = field.get('@metadata') if isinstance(field, dict) and field.get('component') == 'TextField' else None
        ext = meta.get('extensions') if isinstance(meta, dict) else None
        draft_key = ext.get('walkr_draftKey') if isinstance(ext, dict) else None
        rows.append((label, draft_key if isinstance(draft_key, str) and draft_key else None))
    return rows


def client_gone(connection):
    """True when the client closed the socket of its stream (an end of file is readable), or the socket fails."""
    try:
        if not select.select([connection], [], [], 0)[0]:
            return False
        return connection.recv(1, socket.MSG_PEEK) == b''
    except (OSError, ValueError):
        return True


def order(rail_items, pane_items):
    """The one order of the open items: by `since`, the oldest first; for the same time, by the place on the inbox
    page, top first (the rail rows in their page order, then the panes in their page order). Each argument is a list in
    page order. A stable sort keeps the page order inside the same time."""
    return sorted(list(rail_items) + list(pane_items), key=lambda item: item['since'])


class _RailMember:
    """The internal RailHub member of the queue. The hub calls it under its lock: each call only marks the rail as
    changed and wakes the queue thread, which reads the cache of the hub later."""

    def __init__(self, queue):
        self._queue = queue

    def on_snapshot(self, snapshot, *, synced):
        self._queue._rail_changed()

    def on_reset(self, *, connected=False):
        self._queue._rail_changed()

    def on_frame(self, payload):
        self._queue._rail_changed()

    def on_synced(self):
        self._queue._rail_changed()

    def wake(self):
        self._queue._rail_changed()


class OpenQueue:
    """The open items with their first-seen times, and the event stream that sends their order to the pages."""

    def __init__(self, terminals, push=None, rail_hub=None, log=None, *, poll_seconds=POLL_SECONDS,
                 clock=time.time, monotonic=time.monotonic):
        self._terminals = terminals
        self._push = push
        self._rail = rail_hub
        self._log = log or (lambda _msg: None)
        self._poll_seconds = poll_seconds
        self._clock = clock
        self._monotonic = monotonic
        self._cond = threading.Condition()
        self._stopped = False
        self._push_on = False
        self._listeners = 0
        self._thread = None
        self._active = False
        self._idle_until = None
        self._run_id = 0
        self._started_ms = 0
        self._started_at = 0.0
        self._pane_since = {}
        self._pane_items = []
        self._panes_seen = False
        self._own_list_at = None  # the monotonic time of the last list of the queue's own poll
        self._rail_since = OrderedDict()
        self._rail_items = []
        self._rail_seen = False
        self._rail_synced = False
        self._rail_hold_until = None  # the end of the hold of the rows after a drop or a reconnect of the upstream
        self._rail_held = False  # the last read of the rail was held
        self._rail_dirty = False
        self._version = 0
        self._message = None

    # -- the state -------------------------------------------------------------------------------------------------

    def items(self):
        """The open items in their order (a copy)."""
        with self._cond:
            return [dict(item) for item in order(self._rail_items, self._pane_items)]

    def observe_list(self, terminals, run=None):
        """A parsed bridge list (`chat_front.parse_terminal_list` with `ok`): the panes of the queue follow it. Any
        thread may call it; it does nothing while the queue does not run, or when `run` names a run that ended (a list
        that the bridge gave after the end of its run). A list with no `run` is one of the push watcher: the queue uses
        it only while no page listens, and not up to LIST_LIFE_SECONDS after a list of its own, because it can have
        started before that list."""
        with self._cond:
            if not self._active or (run is not None and run != self._run_id):
                return
            mono = self._monotonic()
            if run is None:
                if self._listeners > 0 or (self._own_list_at is not None
                                           and mono - self._own_list_at < LIST_LIFE_SECONDS):
                    return
            else:
                self._own_list_at = mono
            now = _millis(self._clock())
            first = not self._panes_seen
            self._panes_seen = True
            current = {}
            items = []
            for address, kind, href in blocked_panes(terminals):
                if address in current:
                    continue
                since = self._pane_since.get(address)
                if since is None:
                    since = self._started_ms if first else now
                current[address] = since
                items.append({'key': f'pane:{address}:{since}', 'type': 'pane', 'since': since, 'address': address,
                              'kind': kind, 'href': href})
            self._pane_since = current
            self._set_locked(pane_items=items)

    def observe_rail(self, surfaces, *, connected, synced, run=None):
        """The owner-rail cache of the hub: `[(surface id, component map)]` in the order of the hub."""
        with self._cond:
            if not self._active or (run is not None and run != self._run_id):
                return
            mono = self._monotonic()
            if synced:
                self._rail_synced = True
                self._rail_hold_until = None
            elif self._rail_synced:
                # A drop (not connected) or a reconnect of the upstream after a sync: the hub cleared its cache, and a
                # new upstream fills it again up to its sync. The rows of before keep their place and their times
                # until the sync shows which of them are still open, for at most RAIL_HOLD_SECONDS; then the queue
                # follows the cache of the hub.
                if self._rail_hold_until is None:
                    self._rail_hold_until = mono + RAIL_HOLD_SECONDS
                if mono < self._rail_hold_until:
                    self._rail_held = True
                    return
            self._rail_held = False
            now = _millis(self._clock())
            first = not self._rail_seen
            if synced or mono - self._started_at >= RAIL_READY_SECONDS:
                self._rail_seen = True
            items = []
            open_labels = set()
            for sid, components in surfaces:
                if not isinstance(sid, str) or not sid.startswith(rail_front.SURFACE_PREFIX):
                    continue
                for label, draft_key in open_rows(components):
                    label_key = (sid, 'label', label)
                    open_labels.add(label_key)
                    keys = [(sid, 'draft', draft_key), label_key] if draft_key else [label_key]
                    since = next((self._rail_since[key] for key in keys if key in self._rail_since), None)
                    if since is None:
                        since = self._started_ms if first else now
                    for key in keys:
                        self._remember_locked(key, since)
                    items.append({'key': f'rail:{sid}:{label}:{since}', 'type': 'rail', 'since': since,
                                  'surface': sid, 'label': label, 'href': chat_front.LIST_PATH})
            # A label is the name of a row only while it is open: the next report can use it again. A connected
            # upstream that the queue follows shows that a row closed (also with no sync: before the first sync of
            # the run, and after the hold). An upstream that is not connected shows nothing, so the labels keep their
            # times for its return.
            if connected:
                for key in [key for key in self._rail_since if key[1] == 'label' and key not in open_labels]:
                    del self._rail_since[key]
            self._set_locked(rail_items=items)

    def _remember_locked(self, key, since):
        self._rail_since[key] = since
        self._rail_since.move_to_end(key)
        while len(self._rail_since) > MAX_RAIL_TIMES:
            self._rail_since.popitem(last=False)

    def _ready_locked(self):
        rail_ready = (self._rail is None or self._rail_seen
                      or self._monotonic() - self._started_at >= RAIL_READY_SECONDS)
        return self._panes_seen and rail_ready

    def _set_locked(self, pane_items=None, rail_items=None):
        if pane_items is not None:
            self._pane_items = pane_items
        if rail_items is not None:
            self._rail_items = rail_items
        body = json.dumps({'v': 1, 'items': order(self._rail_items, self._pane_items)}, separators=(',', ':'))
        message = f'data: {body}\n\n'.encode('utf-8')
        if message != self._message:
            self._message = message
            self._version += 1
            self._cond.notify_all()

    # -- the run ---------------------------------------------------------------------------------------------------

    def sync(self, _count=None):
        """Read the push state again (at the start and after each change of the subscriptions), then start or stop
        the queue."""
        on = False
        if self._push is not None:
            try:
                on = bool(self._push.enabled() and self._push.has_subscriptions())
            except Exception as error:  # a broken push setup must not stop the queue for the pages
                self._log(f'queue: push state: {type(error).__name__}')
        with self._cond:
            self._push_on = on
        self._follow()

    def _follow(self):
        """Start a run when a page listens or push is on; when neither, the run ends after IDLE_GRACE_SECONDS."""
        with self._cond:
            if self._stopped:
                return
            if self._listeners > 0 or self._push_on:
                self._idle_until = None
                if not self._active:
                    self._start_run_locked()
            elif self._active and self._idle_until is None:
                self._idle_until = self._monotonic() + IDLE_GRACE_SECONDS
            self._cond.notify_all()

    def _start_run_locked(self):
        self._active = True
        self._run_id += 1
        self._started_at = self._monotonic()
        self._started_ms = _millis(self._clock())
        self._pane_since, self._pane_items, self._panes_seen, self._own_list_at = {}, [], False, None
        # Both sources start again: a run never mixes the times of an earlier run with its own.
        self._rail_since = OrderedDict()
        self._rail_items, self._rail_seen, self._rail_synced, self._rail_dirty = [], False, False, True
        self._rail_hold_until, self._rail_held = None, False
        self._message = None
        self._version += 1
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _rail_changed(self):
        with self._cond:
            self._rail_dirty = True
            self._cond.notify_all()

    def _read_rail(self, run):
        hub = self._rail
        with hub.lock:
            surfaces = [(sid, dict(comps)) for sid, comps in hub.surface_components.items()]
            connected, synced = hub.upstream_connected, hub.upstream_synced
        self.observe_rail(surfaces, connected=connected, synced=synced, run=run)

    def _run(self):
        """The one thread of the queue. It serves each run, and it ends when no run is on and it left the rail."""
        holder = [None]  # the internal rail member of this thread, or None
        try:
            self._serve(holder)
        except Exception as error:
            self._log(f'queue: error: {type(error).__name__}')
        finally:
            if holder[0] is not None:
                self._rail.leave_internal(holder[0])
            with self._cond:
                if self._thread is threading.current_thread():
                    self._thread = None
                    self._active = False
                    self._idle_until = None
                self._cond.notify_all()

    def _serve(self, holder):
        run = 0
        tried = 0  # the run whose rail join was tried
        next_poll = 0.0
        while True:
            leave = join = poll = rail = False
            with self._cond:
                if self._stopped:
                    return
                now = self._monotonic()
                if self._active and self._idle_until is not None and now >= self._idle_until:
                    # No page and no push for the whole grace: the run ends, and its times with it.
                    self._active = False
                    self._idle_until = None
                    self._cond.notify_all()
                if not self._active:
                    if holder[0] is None:
                        # The thread ends here, under the lock: the next start of a run starts a new thread.
                        self._thread = None
                        return
                    leave = True
                else:
                    if run != self._run_id:
                        run, next_poll = self._run_id, 0.0
                    join = self._rail is not None and holder[0] is None and tried != run
                    poll = self._listeners > 0 and now >= next_poll
                    # A held read of the rail is read again at the end of the hold, also with no change of the hub.
                    hold_over = self._rail_held and now >= self._rail_hold_until
                    rail = (self._rail_dirty or hold_over) and holder[0] is not None
                    if rail:
                        self._rail_dirty = False
                    if not (join or poll or rail):
                        waits = []
                        if self._listeners > 0:
                            waits.append(max(0.0, next_poll - now))
                        if self._idle_until is not None:
                            waits.append(max(0.0, self._idle_until - now))
                        if self._rail_held and holder[0] is not None:
                            waits.append(max(0.0, self._rail_hold_until - now))
                        # The first answer of a page can wait for the first look at the rail: wake when that wait
                        # ends, so that the streams see the queue ready.
                        rail_wait = self._started_at + RAIL_READY_SECONDS - now
                        if not self._rail_seen and rail_wait > 0:
                            waits.append(rail_wait)
                        self._cond.wait(timeout=min(waits) if waits else None)
                        self._cond.notify_all()
                        continue
            # The rail hub calls its members under its own lock, and a member call takes the lock of the queue: so the
            # queue joins, leaves and reads the hub only outside its own lock.
            if leave:
                member, holder[0] = holder[0], None
                self._rail.leave_internal(member)
                continue
            if join:
                tried = run
                member = _RailMember(self)
                if self._rail.join_internal(member):
                    holder[0] = member
                continue
            if holder[0] is not None and self._rail.deadline is not None:
                member, holder[0] = holder[0], None
                self._rail.leave_internal(member)
                rail = False
            if rail:
                self._read_rail(run)
            if poll:
                next_poll = self._monotonic() + self._poll_seconds
                kind, payload = self._terminals.fetch()
                if kind == 'ok':
                    self.observe_list(payload, run=run)
                else:
                    with self._cond:
                        if self._active and self._run_id == run:
                            # A failed list keeps the panes of before; a page still gets its first answer.
                            self._panes_seen = True
                            self._set_locked()

    def stop(self):
        """The server stops: the streams end and the thread ends."""
        with self._cond:
            self._stopped = True
            self._active = False
            thread = self._thread
            self._cond.notify_all()
        if thread is not None and thread is not threading.current_thread():
            thread.join(JOIN_SECONDS)

    # -- the stream ------------------------------------------------------------------------------------------------

    def stream(self, handler, alive):
        """Answer one admitted request with the event stream of the order, until the client leaves, the session ends
        or the server stops. False when LISTENERS pages listen already (no answer is written then)."""
        with self._cond:
            if self._stopped or self._listeners >= LISTENERS:
                return False
            self._listeners += 1
            self._cond.notify_all()
        self._follow()
        sent = None
        try:
            handler.connection.settimeout(events.SEND_SECONDS)
            handler.send_response(200)
            headers = [('Content-Type', 'text/event-stream; charset=utf-8'), ('Cache-Control', 'no-store'),
                       ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
                       ('Cross-Origin-Resource-Policy', 'same-origin'),
                       ('X-Accel-Buffering', 'no'), ('Connection', 'close')]
            if getattr(handler, 'cookie', None):
                headers.append(('Set-Cookie', handler.cookie))
            for name, value in headers:
                handler.send_header(name, value)
            handler.end_headers()
            handler.close_connection = True
            handler.wfile.write(b': open\n\n')
            handler.wfile.flush()
            beat_at = self._monotonic() + events.BEAT_SECONDS
            while True:
                with self._cond:
                    self._cond.wait_for(
                        lambda: self._stopped or (self._ready_locked() and self._message is not None
                                                  and self._version != sent),
                        timeout=max(0.0, min(GONE_CHECK_SECONDS, beat_at - self._monotonic())))
                    if self._stopped:
                        break
                    message = None
                    if self._ready_locked() and self._message is not None and self._version != sent:
                        message, sent = self._message, self._version
                if message is None:
                    if client_gone(handler.connection):
                        break
                    if self._monotonic() < beat_at:
                        continue
                if not alive():
                    break
                handler.wfile.write(message or b': beat\n\n')
                handler.wfile.flush()
                beat_at = self._monotonic() + events.BEAT_SECONDS
        except OSError:  # the client left, or it did not read for SEND_SECONDS
            pass
        finally:
            with self._cond:
                self._listeners -= 1
            self._follow()
        return True

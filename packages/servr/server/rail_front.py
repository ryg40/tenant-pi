"""The owner-rail WebSocket proxy of servr (/chat/rail/ws).

Phone clients connect to /chat/rail/ws under the same admission and session rules as /chat/ws/<address>. servr holds
at most ONE shared WebSocket connection to the local owner-task producer (`ownerRailUpstream`, ws://127.0.0.1:<port>/a2ui)
for all phone clients: it opens the upstream when the first phone client joins, closes it a short time after the last
phone client leaves, pings it before the producer's 2-minute idle timeout, and reconnects with backoff on a drop
(notifying phone clients with `servr.rail` status frames, including `reset` before each new upstream snapshot and
`no-replay` after `connected` when the replay cache is disabled).

Downstream: every A2UI text frame of the producer goes to every phone client unchanged. A bounded per-surface replay
cache keeps the original producer frames of each live surface since its last `createSurface` (one cached frame per
producer frame per surface, in order, dropping them at `deleteSurface`) so each replay frame keeps valid A2UI batch
boundaries and a phone client that joins later gets the current surfaces without overflowing its output limit. On
cache overflow from accumulated updates, servr reconnects the upstream for a fresh snapshot; if a snapshot alone
exceeds the cache limit, servr logs once, serves live frames without replaying partial state, sends `no-replay` to
late joiners after `connected`, and rebuilds replay only from frames it still holds or fresh creates that fit, without
reconnecting to force a snapshot.

Upstream: servr forwards only the original bytes of a text frame of at most 16 KiB holding a duplicate-key-free
envelope `{"version":"1.0","action":{...}}` whose `surfaceId` starts with `owner-tasks:` (visible ASCII within the
length limit) and matches a live surface currently held by the hub, whose `sourceComponentId` is a rendered Button in
the hub's current component set for that surface, matching the Button's event name (one of the six), each literal
value, and only bound `@path` keys for other context entries. Actions stay revocable until their first byte goes to the
upstream socket; a per-upstream send lock serializes stop, phone membership and the nonblocking first send (and
partial-write continuation checks membership and admission too). If admission or membership ends while a frame is
partly written, servr closes the upstream without finishing it. Each written action logs one line when its last byte is
written with the action name and the surface id, never drafts or other text. Python 3 standard library only.
"""
from collections import deque
import json
import os
import select
import threading
import time
from typing import NamedTuple

import chat_front
import websocket

SOCKET_PATH = '/chat/rail/ws'
SOCKETS = 8
# Producer ws.ts enforces 16 KiB client frames and 1 MiB send queues.
FRAME_BYTES = 16 * 1024
UPSTREAM_FRAME_BYTES = 1024 * 1024
OUTPUT_BYTES = 1024 * 1024
UPSTREAM_OUTPUT_BYTES = 256 * 1024
CACHE_MAX_BYTES = 1024 * 1024
UPSTREAM_QUEUE_MAX = 32
UPSTREAM_READ_MAX_FRAMES = 16
UPSTREAM_READ_MAX_BYTES = 1024 * 1024
PONG_SECONDS = chat_front.PONG_SECONDS
# Keepalive before the producer's 2-minute idle timeout.
UPSTREAM_PING_SECONDS = 30.0
UPSTREAM_PONG_SECONDS = 90.0
IDLE_CLOSE_SECONDS = 5.0
BACKOFF_INITIAL = 0.5
BACKOFF_MAX = 15.0
CONNECT_TIMEOUT = 2.0
KILL_SECONDS = 2.0
TURN_SECONDS, END_SECONDS = 0.25, 0.05

# Producer Button action contract (packages/tenantext/owner-popup/a2ui.ts and producer.ts).
SURFACE_PREFIX = 'owner-tasks:'
SURFACE_ID_MAX_LEN = len(SURFACE_PREFIX) + 128
ACTION_NAMES = frozenset(('choose', 'other', 'confirm', 'toggle', 'send', 'close'))
ACTION_KEYS = frozenset(('name', 'surfaceId', 'sourceComponentId', 'timestamp', 'context'))
CLOSED_REASONS = ('session_end', 'slow_client', 'server_stop', 'ping_timeout')
SYNC_PING = b'rail-sync'


def _status_frame(state):
    return json.dumps({'type': 'servr.rail', 'state': state}, separators=(',', ':')).encode('utf-8')


def _frame_wire_bytes(payload):
    return websocket.frame_size(len(payload), client=False)


HELLO_FRAME = json.dumps({'type': 'servr.hello', 'v': 1, 'limits': {'frame_bytes': FRAME_BYTES}},
                         separators=(',', ':')).encode('utf-8')
HELLO_WIRE_BYTES = _frame_wire_bytes(HELLO_FRAME)
STATUS_CONNECTED_WIRE_BYTES = _frame_wire_bytes(_status_frame('connected'))
CLOSE_WIRE_BYTES = websocket.frame_size(2, client=False)
SHUTDOWN_RESERVE_BYTES = max(
    _frame_wire_bytes(json.dumps({'type': 'servr.closed', 'reason': reason}, separators=(',', ':')).encode('utf-8'))
    for reason in CLOSED_REASONS
) + CLOSE_WIRE_BYTES
REPLAY_BASE_BYTES = HELLO_WIRE_BYTES + STATUS_CONNECTED_WIRE_BYTES + SHUTDOWN_RESERVE_BYTES


def _surface_replay_bytes(frames):
    return sum(_frame_wire_bytes(frame) for frame in frames)


def _valid_surface_id(surface_id):
    return (isinstance(surface_id, str)
            and surface_id.startswith(SURFACE_PREFIX)
            and len(SURFACE_PREFIX) < len(surface_id) <= SURFACE_ID_MAX_LEN
            and all(0x21 <= ord(ch) <= 0x7E for ch in surface_id))


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('Duplicate JSON key.')
        obj[key] = value
    return obj


def _same_json_value(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, dict):
        return len(actual) == len(expected) and all(
            key in expected and _same_json_value(val, expected[key]) for key, val in actual.items()
        )
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(
            _same_json_value(left, right) for left, right in zip(actual, expected)
        )
    return actual == expected


def _iter_json_messages(payload):
    """Parse a UTF-8 JSON object or array and return `[(obj, raw_bytes), ...]` using original bytes."""
    text = payload.decode('utf-8')
    decoder = json.JSONDecoder()
    length = len(text)
    idx = 0
    while idx < length and text[idx] in ' \t\r\n':
        idx += 1
    if idx >= length:
        return []
    if text[idx] == '[':
        idx += 1
        items = []
        while idx < length and text[idx] in ' \t\r\n':
            idx += 1
        if idx < length and text[idx] == ']':
            idx += 1
            while idx < length and text[idx] in ' \t\r\n':
                idx += 1
            if idx != length:
                raise ValueError('Trailing JSON data.')
            return items
        while True:
            while idx < length and text[idx] in ' \t\r\n':
                idx += 1
            obj, end = decoder.raw_decode(text, idx)
            items.append((obj, text[idx:end].encode('utf-8')))
            idx = end
            while idx < length and text[idx] in ' \t\r\n':
                idx += 1
            if idx < length and text[idx] == ',':
                idx += 1
                continue
            if idx < length and text[idx] == ']':
                idx += 1
                break
            raise ValueError('Malformed JSON array.')
        while idx < length and text[idx] in ' \t\r\n':
            idx += 1
        if idx != length:
            raise ValueError('Trailing JSON data.')
        return items
    obj, end = decoder.raw_decode(text, idx)
    raw = text[idx:end].encode('utf-8')
    idx = end
    while idx < length and text[idx] in ' \t\r\n':
        idx += 1
    if idx != length:
        raise ValueError('Trailing JSON data.')
    return [(obj, raw)]


def parse_action(frame):
    """Validate the static envelope, frame size and duplicate-key rules of a client frame. Returns
    `(action_name, surface_id, source_id, context, original_bytes)` or None."""
    if not isinstance(frame, (bytes, bytearray)) or len(frame) > FRAME_BYTES:
        return None

    def no_number(value):
        raise ValueError('A JSON number must be finite.')

    try:
        data = json.loads(frame.decode('utf-8'), parse_constant=no_number, object_pairs_hook=_no_duplicate_keys)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or set(data.keys()) != {'version', 'action'}:
        return None
    if data.get('version') != '1.0':
        return None
    action = data.get('action')
    if not isinstance(action, dict) or set(action.keys()) != ACTION_KEYS:
        return None
    name = action['name']
    surface_id = action['surfaceId']
    source = action['sourceComponentId']
    timestamp = action['timestamp']
    context = action['context']
    if not (isinstance(name, str) and name in ACTION_NAMES and isinstance(surface_id, str)
            and isinstance(source, str) and source and isinstance(timestamp, str) and timestamp
            and isinstance(context, dict)):
        return None
    if not _valid_surface_id(surface_id):
        return None
    return name, surface_id, source, context, bytes(frame)


def valid_action(frame):
    """Return `(action_name, surface_id)` when `frame` passes static envelope validation; else None."""
    parsed = parse_action(frame)
    return (parsed[0], parsed[1]) if parsed is not None else None


def _referenced_ids(comp):
    ids = []
    for key in ('child', 'trigger', 'content'):
        val = comp.get(key)
        if isinstance(val, str):
            ids.append(val)
    children = comp.get('children')
    if isinstance(children, list):
        for item in children:
            if isinstance(item, str):
                ids.append(item)
    elif isinstance(children, dict):
        cid = children.get('componentId')
        if isinstance(cid, str):
            ids.append(cid)
    tabs = comp.get('tabs')
    if isinstance(tabs, list):
        for tab in tabs:
            if isinstance(tab, dict) and isinstance(tab.get('child'), str):
                ids.append(tab['child'])
    return ids


def _reachable_ids(components_by_id):
    if 'root' not in components_by_id:
        return set()
    seen = set()
    stack = ['root']
    while stack:
        cid = stack.pop()
        if cid in seen:
            continue
        comp = components_by_id.get(cid)
        if comp is None:
            continue
        seen.add(cid)
        for child_id in _referenced_ids(comp):
            if child_id not in seen:
                stack.append(child_id)
    return seen


def _button_spec(comp):
    """Extract `(event_name, literals, bound_keys)` from a rendered Button component, or None."""
    if not isinstance(comp, dict) or comp.get('component') != 'Button':
        return None
    action = comp.get('action')
    if not isinstance(action, dict):
        return None
    event = action.get('event')
    if not isinstance(event, dict):
        return None
    name = event.get('name')
    if not isinstance(name, str) or name not in ACTION_NAMES:
        return None
    raw_ctx = event.get('context')
    if raw_ctx is None:
        raw_ctx = {}
    if not isinstance(raw_ctx, dict):
        return None
    literals = {}
    bound = set()
    for key, val in raw_ctx.items():
        if not isinstance(key, str):
            return None
        if isinstance(val, dict) and set(val.keys()) == {'@path'} and isinstance(val.get('@path'), str):
            bound.add(key)
        else:
            literals[key] = val
    return name, literals, frozenset(bound)


class _QueuedAction(NamedTuple):
    session: object
    payload: bytes
    action_name: str
    surface_id: str
    source_id: str
    context: dict
    alive: object
    framed: int


class _PartialAction:
    __slots__ = ('session', 'action_name', 'surface_id', 'alive', 'remaining')

    def __init__(self, session, action_name, surface_id, alive, remaining):
        self.session = session
        self.action_name = action_name
        self.surface_id = surface_id
        self.alive = alive
        self.remaining = remaining


class RailHub:
    """One shared upstream connection to the owner-task producer for all phone rail clients."""

    def __init__(self, host, port, path, log, *, idle_close_seconds=IDLE_CLOSE_SECONDS,
                 up_ping_seconds=UPSTREAM_PING_SECONDS, backoff_initial=BACKOFF_INITIAL,
                 cache_max_bytes=CACHE_MAX_BYTES, up_output_bytes=UPSTREAM_OUTPUT_BYTES,
                 connect_timeout=CONNECT_TIMEOUT):
        self.host, self.port, self.path = host, port, path
        self.log = log
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.change = threading.Condition(self.lock)
        self.clients = set()
        self.internal_clients = set()
        self.deadline = None
        self.thread = None
        self.upstream = None
        self.upstream_connected = False
        self.upstream_synced = False
        self.sync_ping_needed = False
        self.sync_ping_sent = False
        self.state = 'idle'
        self.surfaces = {}
        self.surface_components = {}
        self.surface_buttons = {}
        self.cache_bytes = 0
        self.cache_has_updates = False
        self.cache_disabled = False
        self.cache_overflow_logged = False
        self.up_queue = deque()
        self.up_queue_bytes = 0
        self.up_reserved_bytes = 0
        self.up_outbox_bytes = 0
        self.up_overflowed = False
        self._partial_action = None
        self.idle_since = None
        self.backoff_initial = backoff_initial
        self.backoff = self.backoff_initial
        self.retry_at = 0.0
        self.connected_at = 0.0
        self.up_ping_seconds = up_ping_seconds
        self.up_pong_seconds = max(UPSTREAM_PONG_SECONDS, 3 * self.up_ping_seconds) if self.up_ping_seconds >= 10 else max(0.3, 3 * self.up_ping_seconds)
        self.idle_close_seconds = idle_close_seconds
        self.cache_max_bytes = min(cache_max_bytes, OUTPUT_BYTES)
        self.up_output_bytes = up_output_bytes
        self.connect_timeout = connect_timeout
        self.up_ping_at = 0.0
        self.up_heard_at = 0.0
        self._wake_r, self._wake_w = os.pipe()
        self._stop_r, self._stop_w = os.pipe()
        for fd in (self._wake_r, self._wake_w, self._stop_r, self._stop_w):
            os.set_blocking(fd, False)
        self._closed_pipes = False

    def _wake_locked(self):
        if not self._closed_pipes:
            try:
                os.write(self._wake_w, b'x')
            except OSError:
                pass

    def _signal_stop_locked(self):
        if not self._closed_pipes:
            for fd in (self._stop_w, self._wake_w):
                try:
                    os.write(fd, b'x')
                except OSError:
                    pass

    def _close_pipes_locked(self):
        if not self._closed_pipes:
            self._closed_pipes = True
            for fd in (self._wake_r, self._wake_w, self._stop_r, self._stop_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _drain_wake(self):
        try:
            while os.read(self._wake_r, 4096):
                pass
        except OSError:
            pass

    def _clear_cache_locked(self, *, keep_overflow_logged=False):
        self.surfaces.clear()
        self.surface_components.clear()
        self.surface_buttons.clear()
        self.cache_bytes = 0
        self.cache_has_updates = False
        self.cache_disabled = False
        if not keep_overflow_logged:
            self.cache_overflow_logged = False

    def _clear_up_queue_locked(self):
        self.up_queue.clear()
        self.up_queue_bytes = 0
        self.up_overflowed = False

    def _drop_session_queue_locked(self, session):
        if not self.up_queue:
            return
        kept = deque()
        kept_bytes = 0
        for item in self.up_queue:
            if item.session is not session:
                kept.append(item)
                kept_bytes += item.framed
        self.up_queue = kept
        self.up_queue_bytes = kept_bytes

    def _has_members_locked(self):
        return bool(self.clients or self.internal_clients)

    def _broadcast_locked(self, frame):
        for client in list(self.clients):
            client.push(frame)

    def _broadcast_status_locked(self, state):
        self._broadcast_locked(_status_frame(state))

    def _update_surface_buttons_locked(self, sid, components, *, replace):
        if replace:
            comp_map = {}
        else:
            comp_map = self.surface_components.get(sid)
            if comp_map is None:
                return
        has_root_update = False
        if isinstance(components, list):
            for comp in components:
                if isinstance(comp, dict) and isinstance(comp.get('id'), str):
                    cid = comp['id']
                    comp_map[cid] = comp
                    if cid == 'root':
                        has_root_update = True
        reachable = _reachable_ids(comp_map)
        if replace or has_root_update:
            comp_map = {cid: comp_map[cid] for cid in reachable}
        self.surface_components[sid] = comp_map
        buttons = {}
        for cid in reachable:
            spec = _button_spec(comp_map[cid])
            if spec is not None:
                buttons[cid] = spec
        self.surface_buttons[sid] = buttons

    def _matches_button_locked(self, surface_id, action_name, source_id, context):
        if not _valid_surface_id(surface_id) or surface_id not in self.surface_components:
            return False
        buttons = self.surface_buttons.get(surface_id)
        if not buttons:
            return False
        spec = buttons.get(source_id)
        if spec is None:
            return False
        expected_name, literals, bound = spec
        if action_name != expected_name:
            return False
        for key, expected_val in literals.items():
            if key not in context or not _same_json_value(context[key], expected_val):
                return False
        for key in context:
            if key not in literals and key not in bound:
                return False
        return True

    def join(self, session):
        """Add one phone client, queue its initial status and cached surfaces, and start the upstream loop if idle."""
        with self.lock:
            if self.deadline is not None or len(self.clients) >= SOCKETS:
                return False
            self.clients.add(session)
            self.idle_since = None
            if self.state == 'idle':
                self.state = 'connecting'
                self.retry_at = 0.0
                self.backoff = self.backoff_initial
            session.push(_status_frame(self.state))
            if self.state == 'connected':
                if self.cache_disabled:
                    session.push(_status_frame('no-replay'))
                else:
                    for frames in self.surfaces.values():
                        for frame in frames:
                            session.push(frame)
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            self._wake_locked()
            return True

    def leave(self, session):
        with self.send_lock:
            with self.lock:
                self.clients.discard(session)
                self._drop_session_queue_locked(session)
                if not self._has_members_locked() and self.idle_since is None:
                    self.idle_since = time.monotonic()
                self._wake_locked()
                self.change.notify_all()

    def join_internal(self, member):
        """Add one internal observer (no own producer socket, no phone slot, never forwards actions)."""
        with self.lock:
            if self.deadline is not None:
                return False
            self.internal_clients.add(member)
            self.idle_since = None
            if self.state == 'idle':
                self.state = 'connecting'
                self.retry_at = 0.0
                self.backoff = self.backoff_initial
            if self.state == 'connected':
                if not self.upstream_synced and not self.sync_ping_sent:
                    self.sync_ping_needed = True
                snapshot = {sid: dict(comps) for sid, comps in self.surface_components.items()}
                member.on_snapshot(snapshot, synced=self.upstream_synced)
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
            self._wake_locked()
            return True

    def leave_internal(self, member):
        with self.send_lock:
            with self.lock:
                self.internal_clients.discard(member)
                if not self._has_members_locked() and self.idle_since is None:
                    self.idle_since = time.monotonic()
                self._wake_locked()
                self.change.notify_all()

    def forward(self, session, payload, action_name, surface_id, source_id, context, alive):
        """Queue one validated Button action for the shared upstream, carrying its admission callback."""
        framed = websocket.frame_size(len(payload), client=True)
        with self.lock:
            if self.deadline is not None or not self.upstream_connected or session not in self.clients:
                return False
            if not self._matches_button_locked(surface_id, action_name, source_id, context):
                return False
            if self.up_queue_bytes + self.up_reserved_bytes + self.up_outbox_bytes + framed > self.up_output_bytes:
                self.up_overflowed = True
                self._wake_locked()
                return False
            if len(self.up_queue) >= UPSTREAM_QUEUE_MAX:
                return False
            self.up_queue.append(_QueuedAction(session, payload, action_name, surface_id, source_id, context, alive,
                                               framed))
            self.up_queue_bytes += framed
            self._wake_locked()
        return True

    def stop(self):
        """Stop all phone clients and internal observers, cancel pending connect, and close the shared upstream."""
        with self.send_lock:
            with self.lock:
                if self.deadline is None:
                    self.deadline = time.monotonic() + KILL_SECONDS
                for client in list(self.clients):
                    client.wake()
                for member in list(self.internal_clients):
                    member.wake()
                self._signal_stop_locked()
        with self.lock:
            self.change.wait_for(lambda: not self._has_members_locked() and self.thread is None, KILL_SECONDS + 1)
            if self.thread is None:
                self._close_pipes_locked()

    def _attach_upstream(self, ws):
        def before_queue(_opcode, wire_len):
            with self.lock:
                if (self.up_queue_bytes + self.up_reserved_bytes + self.up_outbox_bytes + wire_len
                        > self.up_output_bytes):
                    self.up_overflowed = True
                    return False
                self.up_reserved_bytes += wire_len
                return True

        def after_queue(wire_len, outbox_len):
            with self.lock:
                self.up_reserved_bytes -= wire_len
                self.up_outbox_bytes = outbox_len

        ws.on_before_queue = before_queue
        ws.on_after_queue = after_queue

    def _finish_close_socket(self, ws, *, flush=True):
        if ws is None:
            return
        if flush and not ws.outbox:
            try:
                ws.close(1000, check=False)
                ws.flush()
            except OSError:
                pass
        ws.shut()
        try:
            ws.sock.close()
        except OSError:
            pass

    def _close_upstream(self, *, flush=True):
        ws = self.upstream
        has_partial = self._partial_action is not None
        self.upstream = None
        self._partial_action = None
        with self.lock:
            self.upstream_connected = False
            self.upstream_synced = False
            self.sync_ping_needed = False
            self.sync_ping_sent = False
            self.up_outbox_bytes = 0
            self.up_reserved_bytes = 0
        self._finish_close_socket(ws, flush=flush and not has_partial)

    def _drop_upstream(self, immediate=False, *, reset_clients=False, flush_close=True):
        self._close_upstream(flush=flush_close)
        now = time.monotonic()
        with self.lock:
            self._clear_cache_locked(keep_overflow_logged=self.cache_disabled and not reset_clients)
            self._clear_up_queue_locked()
            has_clients = self._has_members_locked()
            if has_clients:
                if reset_clients:
                    self._broadcast_status_locked('reset')
                for member in list(self.internal_clients):
                    member.on_reset(connected=False)
                prev = self.state
                self.state = 'reconnecting'
                if prev != 'reconnecting':
                    self._broadcast_status_locked('reconnecting')
        if has_clients:
            if immediate and now - self.connected_at >= 5.0:
                self.retry_at = 0.0
            else:
                self.retry_at = now + self.backoff
                self.backoff = min(self.backoff * 2, BACKOFF_MAX)

    def _flush_upstream_outbox(self):
        """Flush buffered upstream bytes. If a partial action sits at the front of `ws.outbox`, check stop, phone
        membership and admission before writing more bytes; returns `'revoked'` if admission or membership ended so
        the caller closes upstream without finishing it."""
        ws = self.upstream
        if ws is None or ws.gone or not ws.outbox:
            return None
        pa = self._partial_action
        if pa is not None:
            with self.lock:
                if self.deadline is not None:
                    return None
                if pa.session not in self.clients:
                    return 'revoked'
            if not pa.alive():
                pa.session.revoke()
                with self.lock:
                    self._drop_session_queue_locked(pa.session)
                return 'revoked'
        with self.send_lock:
            with self.lock:
                if self.deadline is not None:
                    return None
                if pa is not None and pa.session not in self.clients:
                    return 'revoked'
            sent = ws.flush()
            with self.lock:
                self.up_outbox_bytes = len(ws.outbox)
        if pa is not None and sent > 0:
            pa.remaining -= sent
            if pa.remaining <= 0:
                self._partial_action = None
                ws.defer_flush = False
                self.log(f'rail: action {pa.action_name} {pa.surface_id}')
        return None

    def _flush_up_queue(self):
        """Send at most one queued press while `ws.outbox` and `ws.inbox` are empty. Encodes before the final
        admission check and takes `send_lock` to serialize stop, phone membership and the nonblocking first send.
        Returns True when upstream output exceeds its bound."""
        ws = self.upstream
        if ws is None or ws.closing or ws.ended or ws.inbox:
            return False
        while True:
            with self.lock:
                if self.up_overflowed:
                    return True
                if (self.deadline is not None or ws.outbox or ws.inbox or self._partial_action is not None
                        or ws.closing or ws.ended or not self.up_queue):
                    return False
                item = self.up_queue[0]
                if item.session not in self.clients:
                    self.up_queue.popleft()
                    self.up_queue_bytes -= item.framed
                    continue
                if not self._matches_button_locked(item.surface_id, item.action_name, item.source_id, item.context):
                    self.up_queue.popleft()
                    self.up_queue_bytes -= item.framed
                    continue
            # Encode before taking send_lock; keep the admission read outside locks as the last check before send_lock.
            raw = ws.encode_frame(websocket.TEXT, item.payload)
            if not item.alive():
                item.session.revoke()
                with self.lock:
                    self._drop_session_queue_locked(item.session)
                continue
            sent = -1
            overflowed = False
            with self.send_lock:
                with self.lock:
                    if self.up_overflowed:
                        return True
                    if (self.deadline is not None or ws.outbox or ws.inbox or self._partial_action is not None
                            or ws.closing or ws.ended):
                        return False
                    if not self.up_queue or self.up_queue[0] is not item:
                        continue
                    if item.session not in self.clients:
                        self.up_queue.popleft()
                        self.up_queue_bytes -= item.framed
                        continue
                    if not self._matches_button_locked(item.surface_id, item.action_name, item.source_id, item.context):
                        self.up_queue.popleft()
                        self.up_queue_bytes -= item.framed
                        continue
                    self.up_queue.popleft()
                    self.up_queue_bytes -= item.framed
                    self.up_reserved_bytes += item.framed
                try:
                    sent = ws.try_send(raw)
                finally:
                    with self.lock:
                        self.up_reserved_bytes -= item.framed
                        if sent == 0 and self.deadline is None and not ws.gone and item.session in self.clients:
                            self.up_queue.appendleft(item)
                            self.up_queue_bytes += item.framed
                        elif 0 < sent < len(raw):
                            ws.outbox += raw[sent:]
                            ws.defer_flush = True
                            self._partial_action = _PartialAction(
                                item.session, item.action_name, item.surface_id, item.alive, len(raw) - sent
                            )
                        self.up_outbox_bytes = len(ws.outbox)
                        overflowed = self.up_overflowed or (
                            self.up_queue_bytes + self.up_reserved_bytes + self.up_outbox_bytes > self.up_output_bytes
                        )
            if sent < 0 or ws.gone or sent == 0:
                return overflowed
            if sent < len(raw):
                return overflowed
            self.log(f'rail: action {item.action_name} {item.surface_id}')
            return overflowed

    def _cache_frame_locked(self, payload):
        """Update live surface buttons and per-surface replay frames using original producer bytes. Keeps one cached
        frame per producer frame per surface, in order, so each replay frame keeps valid A2UI batch boundaries. Returns
        `'reconnect'` when accumulated updates overflow the cache, `'disabled'` the first time a snapshot alone
        exceeds the cache limit, else None."""
        try:
            items = _iter_json_messages(payload)
        except (UnicodeDecodeError, ValueError, RecursionError):
            return None
        frame_batches = {}
        for msg, raw in items:
            if not isinstance(msg, dict):
                continue
            create = msg.get('createSurface')
            delete = msg.get('deleteSurface')
            if isinstance(create, dict):
                sid = create.get('surfaceId')
                if isinstance(sid, str) and sid:
                    self._update_surface_buttons_locked(sid, create.get('components'), replace=True)
                    frame_batches[sid] = ('create', [raw])
            elif isinstance(delete, dict):
                sid = delete.get('surfaceId')
                if isinstance(sid, str):
                    self.surface_components.pop(sid, None)
                    self.surface_buttons.pop(sid, None)
                    old = self.surfaces.pop(sid, None)
                    if old:
                        self.cache_bytes -= _surface_replay_bytes(old)
                    frame_batches.pop(sid, None)
            else:
                update = msg.get('updateComponents')
                is_components = isinstance(update, dict)
                if not is_components:
                    update = msg.get('updateDataModel')
                if isinstance(update, dict):
                    sid = update.get('surfaceId')
                    if isinstance(sid, str) and sid:
                        if is_components:
                            self._update_surface_buttons_locked(sid, update.get('components'), replace=False)
                        entry = frame_batches.get(sid)
                        if entry is not None:
                            entry[1].append(raw)
                        else:
                            frame_batches[sid] = ('update', [raw])
        disabled_now = False
        need_reconnect = False
        for sid, (kind, raws) in frame_batches.items():
            frame_bytes = b'[' + b','.join(raws) + b']'
            added = _frame_wire_bytes(frame_bytes)
            if kind == 'create':
                old = self.surfaces.pop(sid, None)
                if old:
                    self.cache_bytes -= _surface_replay_bytes(old)
                if not self.cache_disabled:
                    has_updates = any(len(frames) > 1 for frames in self.surfaces.values())
                    if REPLAY_BASE_BYTES + self.cache_bytes + added <= self.cache_max_bytes:
                        self.surfaces[sid] = [frame_bytes]
                        self.cache_bytes += added
                    elif has_updates:
                        need_reconnect = True
                    else:
                        self.cache_disabled = True
                        if not self.cache_overflow_logged:
                            self.cache_overflow_logged = True
                            disabled_now = True
                else:
                    if REPLAY_BASE_BYTES + self.cache_bytes + added <= self.cache_max_bytes:
                        self.surfaces[sid] = [frame_bytes]
                        self.cache_bytes += added
            elif sid in self.surfaces:
                if not self.cache_disabled:
                    if REPLAY_BASE_BYTES + self.cache_bytes + added <= self.cache_max_bytes:
                        self.surfaces[sid].append(frame_bytes)
                        self.cache_bytes += added
                    else:
                        need_reconnect = True
                else:
                    if REPLAY_BASE_BYTES + self.cache_bytes + added <= self.cache_max_bytes:
                        self.surfaces[sid].append(frame_bytes)
                        self.cache_bytes += added
                    else:
                        old = self.surfaces.pop(sid, None)
                        if old:
                            self.cache_bytes -= _surface_replay_bytes(old)
        self.cache_has_updates = any(len(frames) > 1 for frames in self.surfaces.values())
        if need_reconnect:
            return 'reconnect'
        if self.cache_disabled:
            if (set(self.surfaces.keys()) == set(self.surface_components.keys())
                    and (not self.surface_components or REPLAY_BASE_BYTES + self.cache_bytes <= self.cache_max_bytes)):
                self.cache_disabled = False
                self.cache_overflow_logged = False
            return 'disabled' if disabled_now else None
        return None

    def _on_upstream_text(self, payload):
        with self.lock:
            self._broadcast_locked(payload)
            for member in list(self.internal_clients):
                member.on_frame(payload)
            result = self._cache_frame_locked(payload)
        if result == 'disabled':
            self.log('rail: snapshot exceeds surface cache limit; serving live frames without replay cache')
            return False
        return result == 'reconnect'

    def _drain_upstream_frames(self):
        """Return `(status, frame_count)` where `status` is `'cache_overflow'`, `'output_overflow'`, or None."""
        ws = self.upstream
        if ws is None:
            return None, 0
        count = 0
        for opcode, payload in ws.frames():
            count += 1
            self.up_heard_at = time.monotonic()
            with self.lock:
                self.up_outbox_bytes = len(ws.outbox)
                overflowed = self.up_overflowed or (
                    self.up_queue_bytes + self.up_reserved_bytes + self.up_outbox_bytes > self.up_output_bytes
                )
            if overflowed:
                return 'output_overflow', count
            if opcode == websocket.PONG and payload == SYNC_PING:
                with self.lock:
                    if not self.upstream_synced:
                        self.upstream_synced = True
                        for member in list(self.internal_clients):
                            member.on_synced()
            elif opcode == websocket.TEXT and self._on_upstream_text(payload):
                return 'cache_overflow', count
        with self.lock:
            self.up_outbox_bytes = len(ws.outbox)
            overflowed = self.up_overflowed or (
                self.up_queue_bytes + self.up_reserved_bytes + self.up_outbox_bytes > self.up_output_bytes
            )
        if overflowed:
            return 'output_overflow', count
        return None, count

    def _read_upstream_ready(self):
        """Read ready upstream bytes in a bounded loop until no ready bytes remain or a per-turn cap is hit.
        Returns `(status, capped)`."""
        ws = self.upstream
        if ws is None:
            return None, False
        total_bytes = 0
        total_frames = 0
        while not (ws.closing or ws.ended):
            if total_bytes >= UPSTREAM_READ_MAX_BYTES or total_frames >= UPSTREAM_READ_MAX_FRAMES:
                return None, True
            got = ws.receive()
            if got <= 0:
                break
            total_bytes += got
            status, count = self._drain_upstream_frames()
            total_frames += count
            if status is not None:
                return status, False
        return None, False

    def _step(self):
        """Run one hub turn. Returns True when the worker thread should exit cleanly."""
        if self.deadline is not None:
            self._close_upstream(flush=False)
            with self.lock:
                self._clear_cache_locked()
                self._clear_up_queue_locked()
                self.state = 'idle'
                self.thread = None
                self._close_pipes_locked()
                self.change.notify_all()
            return True

        close_for_idle = False
        ws_to_close = None
        has_partial_idle = False
        with self.lock:
            has_clients = self._has_members_locked()
            idle_since = self.idle_since
            if not has_clients:
                if self.upstream is None:
                    self._clear_cache_locked()
                    self._clear_up_queue_locked()
                    self.state = 'idle'
                    self.thread = None
                    self.change.notify_all()
                    return True
                if idle_since is not None and time.monotonic() >= idle_since + self.idle_close_seconds:
                    close_for_idle = True
                    ws_to_close = self.upstream
                    has_partial_idle = self._partial_action is not None
                    self.upstream = None
                    self._partial_action = None
                    self.upstream_connected = False
                    self.upstream_synced = False
                    self.sync_ping_needed = False
                    self.sync_ping_sent = False
                    self.up_outbox_bytes = 0
                    self.up_reserved_bytes = 0
                    self._clear_cache_locked()
                    self._clear_up_queue_locked()
                    self.state = 'idle'

        if close_for_idle:
            self._finish_close_socket(ws_to_close, flush=not has_partial_idle)
            self.log('rail: upstream closed after idle')
            with self.lock:
                if not self._has_members_locked():
                    self.thread = None
                    self.change.notify_all()
                    return True
            return False

        if self.upstream is None:
            now = time.monotonic()
            if now < self.retry_at:
                wait = min(self.retry_at - now, TURN_SECONDS)
                select.select([self._wake_r, self._stop_r], [], [], wait)
                self._drain_wake()
                return False
            try:
                ws = websocket.connect(self.host, self.port, self.path, UPSTREAM_FRAME_BYTES,
                                       timeout=self.connect_timeout, cancel_fd=self._stop_r)
            except (OSError, websocket.Refused) as error:
                if self.deadline is not None:
                    return False
                self.log(f'rail: upstream connect failed: {type(error).__name__}')
                with self.lock:
                    prev = self.state
                    self.state = 'reconnecting'
                    self.upstream_connected = False
                    self._clear_up_queue_locked()
                    if prev != 'reconnecting':
                        self._broadcast_status_locked('reconnecting')
                self.retry_at = time.monotonic() + self.backoff
                self.backoff = min(self.backoff * 2, BACKOFF_MAX)
                return False
            if self.deadline is not None:
                self._finish_close_socket(ws, flush=False)
                return False
            self._attach_upstream(ws)
            self.upstream = ws
            self.backoff = self.backoff_initial
            now = time.monotonic()
            self.connected_at = now
            self.up_heard_at = now
            self.up_ping_at = now + self.up_ping_seconds
            self.log(f'rail: upstream connected ws://{self.host}:{self.port}{self.path}')
            with self.lock:
                self._clear_cache_locked(keep_overflow_logged=True)
                self.up_outbox_bytes = len(ws.outbox)
                self.up_reserved_bytes = 0
                self.state = 'connected'
                self.upstream_connected = True
                self.upstream_synced = False
                self.sync_ping_needed = False
                need_sync_ping = bool(self.internal_clients)
                self.sync_ping_sent = need_sync_ping
                self._broadcast_status_locked('reset')
                self._broadcast_status_locked('connected')
                for member in list(self.internal_clients):
                    member.on_reset(connected=True)
            if need_sync_ping and not ws.queue(websocket.PING, SYNC_PING):
                with self.lock:
                    overflowed = self.up_overflowed
                if overflowed:
                    self.log('rail: upstream output overflow; reconnecting')
                    self._drop_upstream(immediate=False, flush_close=False)
                    return False
            drain, _ = self._drain_upstream_frames()
            if drain == 'cache_overflow':
                self.log('rail: surface cache overflow; reconnecting upstream')
                self._drop_upstream(immediate=True, flush_close=False)
            elif drain == 'output_overflow':
                self.log('rail: upstream output overflow; reconnecting')
                self._drop_upstream(immediate=False, flush_close=False)
            elif ws.closing or ws.ended:
                self._drop_upstream(immediate=False, flush_close=False)
            return False

        ws = self.upstream
        send_sync_ping = False
        with self.lock:
            pa_left = self._partial_action is not None and self._partial_action.session not in self.clients
            if (self.sync_ping_needed and not self.sync_ping_sent and not self.upstream_synced
                    and self.internal_clients and not (ws.closing or ws.ended)):
                self.sync_ping_needed = False
                self.sync_ping_sent = True
                send_sync_ping = True
            overflowed = self.up_overflowed
        if pa_left:
            self._drop_upstream(immediate=False, flush_close=False)
            return False
        if send_sync_ping and not ws.queue(websocket.PING, SYNC_PING):
            with self.lock:
                overflowed = self.up_overflowed
        if overflowed:
            self.log('rail: upstream output overflow; reconnecting')
            self._drop_upstream(immediate=False, flush_close=False)
            return False
        with self.lock:
            want_write = bool(ws.outbox or (self.up_queue and not ws.closing and not ws.inbox))
        reads = [self._wake_r, self._stop_r]
        if not ws.ended:
            reads.append(ws.sock)
        writes = [ws.sock] if want_write and not ws.ended else []
        timeout = TURN_SECONDS
        if not has_clients and idle_since is not None:
            timeout = min(timeout, max(0.01, idle_since + self.idle_close_seconds - time.monotonic()))
        readable, writable, _ = select.select(reads, writes, [], timeout)
        if self._stop_r in readable:
            return False
        if self._wake_r in readable:
            self._drain_wake()
        # Read ready producer frames in a bounded loop before draining queued presses so Button removals take effect first.
        read_capped = False
        if ws.sock in readable:
            drain, read_capped = self._read_upstream_ready()
            if drain == 'cache_overflow':
                self.log('rail: surface cache overflow; reconnecting upstream')
                self._drop_upstream(immediate=True, flush_close=False)
                return False
            if drain == 'output_overflow':
                self.log('rail: upstream output overflow; reconnecting')
                self._drop_upstream(immediate=False, flush_close=False)
                return False
            if ws.closing or ws.ended:
                self._drop_upstream(immediate=False, flush_close=False)
                return False
        with self.lock:
            overflowed = self.up_overflowed
        if overflowed:
            self.log('rail: upstream output overflow; reconnecting')
            self._drop_upstream(immediate=False, flush_close=False)
            return False
        if ws.sock in writable and ws.outbox:
            if self._flush_upstream_outbox() == 'revoked':
                self._drop_upstream(immediate=False, flush_close=False)
                return False
        if not (ws.closing or ws.ended) and not read_capped and not ws.inbox:
            if self._flush_up_queue():
                self.log('rail: upstream output overflow; reconnecting')
                self._drop_upstream(immediate=False, flush_close=False)
                return False
        now = time.monotonic()
        if ws.closing or ws.ended:
            self._drop_upstream(immediate=False, flush_close=False)
            return False
        if now - self.up_heard_at >= self.up_pong_seconds:
            self.log('rail: upstream ping timeout; reconnecting')
            self._drop_upstream(immediate=False, flush_close=False)
            return False
        if now >= self.up_ping_at:
            self.up_ping_at = now + self.up_ping_seconds
            if not ws.queue(websocket.PING, b'rail'):
                with self.lock:
                    overflowed = self.up_overflowed
                if overflowed:
                    self.log('rail: upstream output overflow; reconnecting')
                    self._drop_upstream(immediate=False, flush_close=False)
                    return False
        return False

    def _run(self):
        try:
            while True:
                try:
                    if self._step():
                        return
                except Exception as error:
                    self.log(f'rail: upstream error: {type(error).__name__}')
                    if self.deadline is not None:
                        return
                    self._drop_upstream(immediate=False, reset_clients=True, flush_close=False)
        finally:
            ws_to_close = None
            with self.lock:
                if self.thread is threading.current_thread():
                    ws_to_close = self.upstream
                    self.upstream = None
                    self._partial_action = None
                    self.upstream_connected = False
                    self.upstream_synced = False
                    self.sync_ping_needed = False
                    self.sync_ping_sent = False
                    self.up_outbox_bytes = 0
                    self.up_reserved_bytes = 0
            if ws_to_close is not None:
                self._finish_close_socket(ws_to_close, flush=False)
            with self.lock:
                if self.thread is threading.current_thread():
                    self._clear_cache_locked()
                    self._clear_up_queue_locked()
                    self.state = 'idle'
                    self.thread = None
                if self.deadline is not None and self.thread is None:
                    self._close_pipes_locked()
                self.change.notify_all()


def serve(handler, hub, alive):
    """Answer one admitted request to /chat/rail/ws with a WebSocket. Returns None, or (status, code, message, headers)
    when no socket was opened."""
    try:
        accept = websocket.accept_value(handler)
    except websocket.Refused as refused:
        return refused.status, 'INVALID_REQUEST', refused.message, refused.headers
    session = Session(hub, alive)
    if not hub.join(session):
        session.close_pipes()
        return 503, 'BUSY', f'At most {SOCKETS} owner-rail sockets can be open at one time.', {}
    try:
        renewed = {'Set-Cookie': handler.cookie} if handler.cookie else {}
        session.run(websocket.upgrade(handler, accept, FRAME_BYTES, renewed))
    except Exception as error:
        hub.log(f'rail: client error: {type(error).__name__}')
    finally:
        hub.leave(session)
        session.close_pipes()
    return None


class Session:
    """One phone WebSocket attached to the shared RailHub."""

    def __init__(self, hub, alive, *, output_bytes=OUTPUT_BYTES):
        self.hub, self.alive = hub, alive
        self.output_bytes = output_bytes
        self.ws = None
        self.pings, self.count = {}, 0
        self.lock = threading.Lock()
        self.pending = deque()
        self.pending_bytes = 0
        # Reserve space for servr.hello and the bounded shutdown frames (servr.closed + Close).
        self.hello_reserve = HELLO_WIRE_BYTES
        self.shutdown_reserve = SHUTDOWN_RESERVE_BYTES
        self.reserved_bytes = self.hello_reserve + self.shutdown_reserve
        self.outbox_bytes = 0
        self.overflowed = False
        self.revoked = False
        self.closed_pipes = False
        self.wake_r, self.wake_w = os.pipe()
        os.set_blocking(self.wake_r, False)
        os.set_blocking(self.wake_w, False)

    def _wake_locked(self):
        if not self.closed_pipes:
            try:
                os.write(self.wake_w, b'x')
            except OSError:
                pass

    def wake(self):
        with self.lock:
            self._wake_locked()

    def revoke(self):
        with self.lock:
            if self.closed_pipes or self.revoked:
                return
            self.revoked = True
            self.pending.clear()
            self.pending_bytes = 0
            self._wake_locked()

    def _sync_outbox(self):
        size = len(self.ws.outbox) if self.ws is not None else 0
        with self.lock:
            self.outbox_bytes = size

    def _attach_ws(self, ws):
        def before_queue(opcode, wire_len):
            with self.lock:
                use_shutdown = 0
                if opcode == websocket.CLOSE:
                    self.pending.clear()
                    self.pending_bytes = 0
                    use_shutdown = min(self.shutdown_reserve, wire_len)
                total = self.pending_bytes + (self.reserved_bytes - use_shutdown) + self.outbox_bytes + wire_len
                if total > self.output_bytes:
                    self.overflowed = True
                    self.pending.clear()
                    self.pending_bytes = 0
                    return False
                if use_shutdown:
                    self.reserved_bytes -= use_shutdown
                    self.shutdown_reserve -= use_shutdown
                self.reserved_bytes += wire_len
                return True

        def after_queue(wire_len, outbox_len):
            with self.lock:
                self.reserved_bytes -= wire_len
                self.outbox_bytes = outbox_len

        ws.on_before_queue = before_queue
        ws.on_after_queue = after_queue

    def push(self, frame):
        framed = websocket.frame_size(len(frame), client=False)
        with self.lock:
            if self.closed_pipes or self.overflowed or self.revoked:
                return
            if self.pending_bytes + self.reserved_bytes + self.outbox_bytes + framed > self.output_bytes:
                self.overflowed = True
                self.pending.clear()
                self.pending_bytes = 0
                self._wake_locked()
                return
            self.pending.append((frame, framed))
            self.pending_bytes += framed
            self._wake_locked()

    def close_pipes(self):
        with self.lock:
            if self.closed_pipes:
                return
            self.closed_pipes = True
            self.pending.clear()
            self.pending_bytes = 0
            for fd in (self.wake_r, self.wake_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _drain_wake(self):
        try:
            while os.read(self.wake_r, 4096):
                pass
        except OSError:
            pass

    def _drain_pending(self):
        while True:
            with self.lock:
                if self.ws.closing or self.ws.ended:
                    return
                if self.revoked:
                    action = 'session_end'
                    item = None
                elif self.overflowed:
                    action = 'slow_client'
                    item = None
                elif not self.pending:
                    return
                else:
                    action = None
                    item = self.pending.popleft()
                    frame, framed = item
                    self.pending_bytes -= framed
                    self.reserved_bytes += framed
            if action is not None:
                self.end(action)
                return
            try:
                self.ws.queue(websocket.TEXT, frame, check=False)
            finally:
                with self.lock:
                    self.reserved_bytes -= framed
                    self.outbox_bytes = len(self.ws.outbox)

    def say(self, kind, **fields):
        payload = json.dumps({'type': kind, **fields}, separators=(',', ':')).encode('utf-8')
        if not self.ws.queue(websocket.TEXT, payload) and not (self.ws.closing or self.ws.ended):
            with self.lock:
                overflowed = self.overflowed
            if overflowed:
                self.end('slow_client')

    def end(self, reason):
        if self.ws is None or self.ws.closing or self.ws.ended:
            return
        closed_payload = json.dumps({'type': 'servr.closed', 'reason': reason},
                                    separators=(',', ':')).encode('utf-8')
        need = _frame_wire_bytes(closed_payload) + CLOSE_WIRE_BYTES
        with self.lock:
            self.pending.clear()
            self.pending_bytes = 0
            if self.shutdown_reserve:
                self.reserved_bytes -= self.shutdown_reserve
                self.shutdown_reserve = 0
            outbox_len = len(self.ws.outbox)
            self.outbox_bytes = outbox_len
            has_room = outbox_len + self.reserved_bytes + need <= self.output_bytes
        if not has_room:
            # No room left within output_bytes: close the transport without queueing shutdown frames.
            self.ws.closing = True
            self.ws.gone = True
            self.ws.inbox.clear()
            self.ws.outbox.clear()
            self.ws.shut()
            self._sync_outbox()
            return
        self.ws.queue(websocket.TEXT, closed_payload, check=False)
        self.ws.close(check=False)
        self._sync_outbox()

    def run(self, ws):
        self.ws = ws
        self._attach_ws(ws)
        self.every = chat_front.ping_seconds()
        self.pong_at = time.monotonic()
        self.ping_at = self.pong_at + self.every
        try:
            if HELLO_WIRE_BYTES <= self.output_bytes:
                self.ws.queue(websocket.TEXT, HELLO_FRAME, check=False)
            else:
                self.ws.closing = True
                self.ws.gone = True
                self.ws.inbox.clear()
                self.ws.shut()
        finally:
            with self.lock:
                self.reserved_bytes -= self.hello_reserve
                self.hello_reserve = 0
                self.outbox_bytes = len(self.ws.outbox)
        try:
            if not (ws.closing or ws.ended):
                self._drain_pending()
            if not (ws.closing or ws.ended):
                self.frames()
            while not (ws.closing or ws.ended):
                self.turn()
        finally:
            self.finish()

    def turn(self):
        ws = self.ws
        ending = ws.closing or ws.ended
        reads = [] if ending else [self.wake_r]
        if not ws.ended and (ws.closing or len(ws.outbox) <= self.output_bytes):
            reads.append(ws.sock)
        writes = [ws.sock] if ws.outbox and not ws.ended else []
        readable, writable, _ = select.select(reads, writes, [], END_SECONDS if ending else TURN_SECONDS)
        if ws.sock in writable:
            ws.flush()
            self._sync_outbox()
        if self.wake_r in readable:
            self._drain_wake()
            self._drain_pending()
        if ws.sock in readable:
            ws.receive()
            self.frames()
            self._sync_outbox()
        if not (ws.closing or ws.ended):
            self.times()
            self._sync_outbox()
        if not (ws.closing or ws.ended):
            with self.lock:
                overflowed = self.overflowed
            if overflowed or len(ws.outbox) > self.output_bytes:
                self.end('slow_client')
        elif ws.closing and not ws.ended:
            with self.lock:
                overflowed = self.overflowed
            if overflowed and len(ws.outbox) > self.output_bytes:
                ws.gone = True
                ws.inbox.clear()
                ws.outbox.clear()
                ws.shut()
                self._sync_outbox()

    def frames(self):
        for opcode, payload in self.ws.frames():
            if self.overflowed:
                self.end('slow_client')
                return
            if opcode == websocket.PONG:
                self.pong(payload)
                if self.ws.closing or self.ws.ended:
                    return
                continue
            parsed = parse_action(payload)
            if parsed is None:
                continue
            if not self.alive():
                self.end('session_end')
                return
            action_name, surface_id, source_id, context, raw = parsed
            self.hub.forward(self, raw, action_name, surface_id, source_id, context, self.alive)
        if not (self.ws.closing or self.ws.ended) and self.overflowed:
            self.end('slow_client')

    def pong(self, payload):
        sent = self.pings.pop(payload, None)
        if sent is not None:
            self.pong_at = time.monotonic()
            self.pings = {key: value for key, value in self.pings.items() if value > sent}
            self.say('servr.rtt', ms=round((self.pong_at - sent) * 1000, 2))

    def times(self):
        now = time.monotonic()
        if self.hub.deadline is not None:
            self.end('server_stop')
        elif now >= self.ping_at and not self.alive():
            self.end('session_end')
        elif now - self.pong_at >= PONG_SECONDS:
            self.end('ping_timeout')
        elif now >= self.ping_at:
            self.count += 1
            payload = str(self.count).encode()
            self.ping_at = now + self.every
            self.pings[payload] = now
            if not self.ws.queue(websocket.PING, payload):
                with self.lock:
                    overflowed = self.overflowed
                if overflowed:
                    self.end('slow_client')

    def finish(self):
        deadline = self.hub.deadline or time.monotonic() + KILL_SECONDS
        while time.monotonic() < deadline and not self.ws.ended:
            self.turn()
        if self.ws.ended:
            self.ws.shut()

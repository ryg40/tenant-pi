"""The Chatr section of servr: the list page of the terminals of the Herdr app, the thread page of one terminal, and the
WebSocket of that page to the chat bridge.

The bridge is the program herdr-chat-bridge of the Herdr app, on the PATH of this server. Each open page has one
WebSocket, and each WebSocket has one bridge as its child process (`stream <address>`). The session is one loop in
the thread of its request: it sends each line of the bridge as one text frame, unchanged, and gives a frame of the
page to the bridge as one line when it is a command (COMMANDS); each other frame of the page gets `servr.error`. It
adds only its own frames `servr.hello` (the first), `servr.rtt`, `servr.error` and `servr.closed` (the last). The
bridge and not this module decides if a command is safe. A socket lives only as long as the login session of its
handshake: the session is checked at each ping, and before each write of a command to the bridge.

Each wait has a limit. The bridge gets the end of its input when its socket ends, and it is killed after KILL_SECONDS;
its place is free when it is gone. The log holds only the start and the stop of a bridge: never a line, a frame or an
environment value. The list page has one short child (`list`) for all requests (Terminals). Python 3 standard library
only.
"""
import contextlib
import html
import json
import os
import re
import select
import shutil
import signal
import subprocess
import threading
import time

import walkr_front
import websocket

PROGRAM = 'herdr-chat-bridge'
# The limits of the WebSocket contract: sockets at one time, the largest frame of the page, the longest line of the
# bridge with its line end, the time between two pings, the time with no pong, and the time before the kill.
SOCKETS = 4
FRAME_BYTES = 64 * 1024
LINE_BYTES = 256 * 1024
PING_SECONDS = 15
PONG_SECONDS = 45
# A test seam, not a setting: a shorter time between two pings, from MIN_PING_SECONDS up. `servr start` gives it to the
# server; it reaches no bridge (child_env).
PING_ENV = 'SERVR_CHAT_PING_SECONDS'
MIN_PING_SECONDS = 0.1
KILL_SECONDS = 2
# The time that the mode `list` of the bridge has, and the time that its answer serves the list page. Its output has the
# limit LINE_BYTES.
LIST_SECONDS = 5
KEEP_SECONDS = 2
# The error codes of the mode `list`. The list page shows no other code.
LIST_CODES = ('no_hc', 'no_core', 'hc_failed', 'hc_timeout', 'unsupported', 'old_node', 'usage', 'internal')
# A bridge that does not read keeps at most this much waiting input; then it ends. A page that does not read keeps at
# most this much waiting output; then its frames wait in its socket until the pong limit ends it.
INPUT_BYTES = 4 * FRAME_BYTES
OUTPUT_BYTES = 4 * LINE_BYTES
READ_BYTES = 64 * 1024
# The longest wait of one turn of the loop, and of one turn while the session ends.
TURN_SECONDS, END_SECONDS = 0.25, 0.05
# A terminal address: one or two parts, for example `t12` or `host/t12`. It is an argument of the bridge, so no part
# starts with `-`.
ADDRESS = r'(?P<address>(?=.{1,128}\Z)[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?)'
LIST_PATH = '/chat'
PAGE_PREFIX = '/chat/t/'
PAGE_PATH = re.compile(PAGE_PREFIX + ADDRESS)
SOCKET_PREFIX = '/chat/ws/'
SOCKET_PATH = re.compile(SOCKET_PREFIX + ADDRESS)
COMMANDS = ('prompt.send', 'turn.stop')
# The variables of the bridge beside those of walkr_front.child_env: the language, and the places where the bridge
# finds the sessions and the Herdr app.
NAMES = ('LANG', 'LANGUAGE', 'CLAUDE_CONFIG_DIR', 'PI_CODING_AGENT_DIR', 'HC_SOCKET', 'HERDR_APP_HOME')
# The head of the thread page: its style, the vendored marked for the Markdown of a message, and its script.
HEAD = ('<link rel="stylesheet" href="/static/chat.css">\n<script src="/static/vendor/marked.umd.js"></script>\n'
        '<script type="module" src="/static/chat.js"></script>\n')
# The icons of the thread page, as symbols that chat.js names. No text of a session is in this markup.
ICONS = (
    '<svg class="sprite" aria-hidden="true"><defs>'
    '<symbol id="sprig" viewBox="0 0 24 24"><path d="M12 22.5V8" fill="none" stroke="currentColor" stroke-width="1.6" '
    'stroke-linecap="round"/><g fill="currentColor"><ellipse cx="12" cy="3.6" rx="2" ry="2.6"/>'
    '<ellipse cx="8.6" cy="7.4" rx="1.9" ry="2.7" transform="rotate(-32 8.6 7.4)"/>'
    '<ellipse cx="15.4" cy="7.4" rx="1.9" ry="2.7" transform="rotate(32 15.4 7.4)"/>'
    '<ellipse cx="8.2" cy="12.4" rx="1.9" ry="2.7" transform="rotate(-38 8.2 12.4)"/>'
    '<ellipse cx="15.8" cy="12.4" rx="1.9" ry="2.7" transform="rotate(38 15.8 12.4)"/>'
    '<ellipse cx="8.6" cy="17.2" rx="1.6" ry="2.3" transform="rotate(-44 8.6 17.2)"/>'
    '<ellipse cx="15.4" cy="17.2" rx="1.6" ry="2.3" transform="rotate(44 15.4 17.2)"/></g></symbol>'
    '<symbol id="signal" viewBox="0 0 24 24"><path d="M5 12.5a10 10 0 0 1 14 0M8 15.8a5.6 5.6 0 0 1 8 0"/>'
    '<circle cx="12" cy="19" r="1.2" fill="currentColor"/></symbol>'
    '<symbol id="again" viewBox="0 0 24 24"><path d="M20 12a8 8 0 1 1-2.6-5.9M20 3v4.5h-4.5"/></symbol>'
    '<symbol id="arc" viewBox="0 0 24 24"><path d="M12 3a9 9 0 1 1-8.2 5.3" stroke-width="3.4"/></symbol>'
    '<symbol id="term" viewBox="0 0 24 24"><path d="M5 7l5 5-5 5M12.5 17H19"/></symbol>'
    '<symbol id="chev" viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></symbol>'
    '<symbol id="think" viewBox="0 0 24 24"><path d="M9.5 18.5h5M10.5 21h3M12 3a6.2 6.2 0 0 0-3.8 11.1c.8.7 1.3 1.4 '
    '1.3 2.4h5c0-1 .5-1.7 1.3-2.4A6.2 6.2 0 0 0 12 3z"/></symbol>'
    '<symbol id="file" viewBox="0 0 24 24"><path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6"/></symbol>'
    '<symbol id="pen" viewBox="0 0 24 24"><path d="M4 20l1-4.5L16 4.5a2.1 2.1 0 0 1 3 3L8 19z"/></symbol>'
    '<symbol id="up" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></symbol>'
    '<symbol id="folder" viewBox="0 0 24 24"><path d="M3.5 6.5h6l2 2.5h9v10h-17z"/></symbol>'
    '<symbol id="ask" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.5a2.5 2.5 0 1 1 3.5 '
    '2.4c-.8.4-1.1.9-1.1 1.6"/><circle cx="12" cy="16.5" r=".8" fill="currentColor"/></symbol>'
    '<symbol id="q" viewBox="0 0 24 24"><path d="M8.6 9a3.4 3.4 0 1 1 4.9 3.1c-1 .5-1.5 1.2-1.5 2.3" fill="none" '
    'stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/><circle cx="12" cy="18.3" r="1.5" '
    'fill="currentColor" stroke="none"/></symbol>'
    '</defs></svg>')
# The thread page. chat.js fills each part with an id; with no script the page shows the address and the start line.
# The thread scrolls in the area #scroll. The button #to-end shows while the view does not follow the end of the
# thread. After a press with the keys, the focus goes to its bar .corner, so the next Tab reaches the composer.
THREAD = ('<div id="chat" class="chat" data-address="{address}">\n' + ICONS + '\n'
          '<header class="head">\n'
          '<span class="mark"><svg aria-hidden="true"><use href="#sprig"/></svg></span>\n'
          '<div class="who"><b><span id="agent">Terminal</span><span id="model" class="model"></span></b>'
          '<small id="where">{address}</small></div>\n'
          '<span class="gap"></span>\n'
          '<span id="state" class="state" role="status" data-state="none"><i class="dot"></i>'
          '<span id="state-text">No state</span></span>\n'
          '<span id="needs" class="needs" hidden></span>\n'
          '<span id="live" class="link" data-link="connecting"><svg class="i" aria-hidden="true">'
          '<use href="#signal"/></svg><span id="live-text">Connecting</span></span>\n'
          '</header>\n'
          '<div id="scroll" class="scroll" tabindex="-1">\n'
          '<div class="col thread">\n{missing}\n'
          '<p id="earlier" class="earlier" hidden></p>\n'
          '<p id="loading" class="loading" role="status">The page starts.</p>\n'
          '<div id="thread" class="turns" aria-live="polite"></div>\n'
          '<p id="problem" class="problem" role="status" hidden></p>\n'
          '<p id="ended" class="ended" role="status" hidden></p>\n'
          '<div class="corner" tabindex="-1"><button id="to-end" class="to-end" type="button" '
          'aria-label="Go to the end of the chat" title="Go to the end of the chat" hidden>'
          '<svg class="i" aria-hidden="true"><use href="#up"/></svg></button></div>\n'
          '</div>\n'
          '</div>\n'
          '<div class="dock"><div class="col"><div id="place" class="place"></div></div></div>\n'
          '</div>')
MISSING = ('<p id="missing"{hidden}>The Herdr chat bridge is not installed. The command '
           '<code>scripts/mods-local install --with-chat-bridge</code> of the Herdr app (the repository <code>tenant-herdr</code>) '
           f'writes the launcher <code>{PROGRAM}</code>.</p>')


def program():
    """The path of the bridge on the PATH of this process, or None. Each call looks again, so an install shows with no
    restart."""
    return shutil.which(PROGRAM, path=os.environ.get('PATH', ''))


def installed():
    """True when program() finds the bridge: the status answers then name the section."""
    return program() is not None


def child_env():
    """The whole environment of the bridge: PATH, HOME and the XDG variables, the language and NAMES, when set."""
    return {**walkr_front.child_env(), **{name: value for name, value in os.environ.items()
                                          if name in NAMES or name.startswith('LC_')}}


def ping_seconds():
    """PING_SECONDS, or the shorter time of PING_ENV when it is a number in the range."""
    try:
        value = float(os.environ.get(PING_ENV, ''))
    except ValueError:
        return PING_SECONDS
    return value if MIN_PING_SECONDS <= value <= PING_SECONDS else PING_SECONDS


def page(address):
    """(head, body) of the thread page. With no bridge, the page says so and loads no script."""
    if program() is None:
        return '', MISSING.format(hidden='')
    return HEAD, THREAD.format(address=html.escape(address), missing=MISSING.format(hidden=' hidden'))


def shown(value):
    """One text of the list as HTML. It is the text of another program; a lone surrogate has no UTF-8 form."""
    return html.escape(value.encode('utf-8', 'replace').decode('utf-8')) if isinstance(value, str) else ''


def terminal_row(terminal):
    """The row of one terminal of the list. It links to the thread page when a chat is possible and the address is one
    of PAGE_PATH."""
    address, chat = terminal.get('address'), terminal.get('chat')
    path = PAGE_PREFIX + address if isinstance(address, str) else ''
    name, detail = shown(terminal.get('name')), shown(address)
    if not name:
        name, detail = detail, ''
    if chat in ('record', 'guessed') and PAGE_PATH.fullmatch(path):
        name, chat = f'<a class="title" href="{html.escape(path)}">{name}</a>', shown(chat)
    else:
        name, chat = f'<span class="title">{name}</span>', '<span class="none">no chat</span>'
    return (f'<tr><td class="name">{name}<span class="file">{detail}</span></td>'
            f'<td>{shown(terminal.get("agent"))}</td><td>{shown(terminal.get("state"))}</td>'
            f'<td><span class="file">{shown(terminal.get("cwd"))}</span></td><td>{chat}</td></tr>')


def list_failure(reason=''):
    """The line of the list page in place of the list. `reason` is HTML."""
    return f'<p id="failure">The Herdr chat bridge gave no list of the terminals{reason}. Load the page again.</p>'


def terminal_list(raw, code):
    """The body of the list page for the output and the exit code of the mode `list`."""
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        data = None
    data = data if isinstance(data, dict) else {}
    terminals = data.get('terminals')
    if (code != 0 or data.get('v') != 1 or not isinstance(terminals, list)
            or not all(isinstance(terminal, dict) for terminal in terminals)):
        known = data.get('type') == 'error' and data.get('code') in LIST_CODES
        return list_failure(f' (<code>{data["code"]}</code>)' if known else '')
    if not terminals:
        return '<p>No terminal of the Herdr app runs an agent.</p>'
    columns = ('Terminal', 'Agent', 'State', 'Folder', 'Chat')
    return ('<table id="terminals">\n<thead><tr>' + ''.join(f'<th scope="col">{column}</th>' for column in columns)
            + '</tr></thead>\n<tbody>\n' + '\n'.join(map(terminal_row, terminals)) + '\n</tbody>\n</table>')


class Terminals:
    """The list page of one server run. One child runs at a time, and its answer, also a failure, serves each request
    of the next KEEP_SECONDS."""

    def __init__(self, log):
        self.log = log
        self.change = threading.Condition()
        self.running = self.stopped = False
        # (the time of the last answer, the body), or None.
        self.last = None

    def body(self):
        """The body of the list page. With no bridge, the page says so."""
        path = program()
        if path is None:
            return MISSING.format(hidden='')
        with self.change:
            free = self.change.wait_for(lambda: not self.running, LIST_SECONDS + 2 * KILL_SECONDS)
            if self.last and time.monotonic() - self.last[0] < KEEP_SECONDS:
                return self.last[1]
            if not free or self.stopped:
                return list_failure()
            self.running = True
        body = list_failure()
        try:
            body = self.run(path)
        except Exception as error:  # the text of an error can hold a line
            self.log(f'chat: list: {type(error).__name__}')
        finally:
            with self.change:
                self.last, self.running = (time.monotonic(), body), False
                self.change.notify_all()
        return body

    def run(self, path):
        """The body from one child. It is killed at LIST_SECONDS, above LINE_BYTES and at the stop of the server."""
        with self.change:
            if self.stopped:
                return list_failure()
            child = subprocess.Popen([path, 'list'], env=child_env(), bufsize=0, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        output, data, end = child.stdout, bytearray(), time.monotonic() + LIST_SECONDS
        try:
            while len(data) <= LINE_BYTES and not self.stopped:
                wait = min(end - time.monotonic(), TURN_SECONDS)
                if wait <= 0:
                    return list_failure(f' within {LIST_SECONDS} seconds')
                exited = child.poll() is not None
                if output.closed and exited:
                    return terminal_list(data, child.returncode)
                if output.closed:
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        child.wait(wait)
                elif select.select([output], [], [], wait)[0]:
                    chunk = os.read(output.fileno(), READ_BYTES)
                    data += chunk
                    if not chunk:
                        output.close()
                elif exited:
                    output.close()  # a process that the bridge left behind holds its output open
            return list_failure()
        finally:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except OSError:
                    child.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    child.wait(KILL_SECONDS)
            output.close()

    def stop(self):
        """The server stops: no child starts any more, and the running one is killed."""
        with self.change:
            self.stopped = True
            self.change.wait_for(lambda: not self.running, LIST_SECONDS)


def command(frame):
    """True when a frame of the page is a command for the bridge: one JSON object with a type of COMMANDS. A frame with
    a raw line end is none: it would be more than one line of the bridge."""
    if b'\n' in frame or b'\r' in frame:
        return False

    def no_number(value):
        raise ValueError('A JSON number must be finite.')
    try:
        data = json.loads(frame.decode('utf-8'), parse_constant=no_number)
    except (ValueError, RecursionError):
        return False
    return isinstance(data, dict) and data.get('type') in COMMANDS


class Chats:
    """The sockets of one server run."""

    def __init__(self, log):
        self.log = log
        self.change = threading.Condition()
        self.sessions = set()
        # The time when each session must be over, from the stop of the server on.
        self.deadline = None

    def join(self, session):
        """True when the session got one of the SOCKETS places."""
        with self.change:
            if self.deadline is not None or len(self.sessions) >= SOCKETS:
                return False
            self.sessions.add(session)
            return True

    def leave(self, session):
        with self.change:
            self.sessions.discard(session)
            self.change.notify_all()

    def stop(self):
        """The server stops: each page gets `servr.closed`, and each bridge ends. No session waits for its page or for
        its bridge longer than KILL_SECONDS; the last moment is for the kill."""
        with self.change:
            self.deadline = time.monotonic() + KILL_SECONDS
            self.change.wait_for(lambda: not self.sessions, KILL_SECONDS + 1)


def serve(handler, address, chats, alive):
    """Answer one admitted request with a WebSocket, until the page or the bridge leaves, the login session ends or the
    server stops. `alive()` is True while the login session of the handshake lives. Returns None, or (status, code,
    message, headers) of the plain answer when no socket was opened."""
    try:
        accept = websocket.accept_value(handler)
    except websocket.Refused as refused:
        return refused.status, 'INVALID_REQUEST', refused.message, refused.headers
    session = Session(address, chats, alive)
    if not chats.join(session):
        return 503, 'BUSY', f'At most {SOCKETS} chat pages can be open at one time.', {}
    try:
        renewed = {'Set-Cookie': handler.cookie} if handler.cookie else {}
        session.run(websocket.upgrade(handler, accept, FRAME_BYTES, renewed))
    except Exception as error:  # the text of an error can hold a line or a frame
        chats.log(f'chat: {address}: {type(error).__name__}')
    finally:
        chats.leave(session)
    return None


class Session:
    """One WebSocket with its bridge. All of it runs in one thread."""

    def __init__(self, address, chats, alive):
        self.address, self.chats, self.alive = address, chats, alive
        self.ws = self.child = None
        # The bytes that wait for the bridge, and the bytes of the bridge that are no whole line yet.
        self.input, self.lines = bytearray(), bytearray()
        # The pings with no pong: payload -> time.
        self.pings, self.count = {}, 0

    def run(self, ws):
        self.ws = ws
        self.every = ping_seconds()
        self.pong_at = time.monotonic()
        self.ping_at = self.pong_at + self.every
        self.say('servr.hello', v=1, limits={'line_bytes': LINE_BYTES, 'command_bytes': FRAME_BYTES})
        try:
            self.start()
            # The frames that came with the handshake.
            self.frames()
            while not (ws.closing or ws.ended):
                self.turn()
        finally:
            self.finish()

    def say(self, kind, **fields):
        self.ws.queue(websocket.TEXT, json.dumps({'type': kind, **fields}, separators=(',', ':')).encode())

    def end(self, reason):
        """This side ends the socket: `servr.closed` is the last frame before the Close frame."""
        self.say('servr.closed', reason=reason)
        self.ws.close()

    def start(self):
        if self.chats.deadline is not None:
            self.end('server_stop')
            return
        path = program()
        if path is None:
            self.end('bridge_missing')
            return
        try:
            self.child = subprocess.Popen([path, 'stream', self.address], env=child_env(), bufsize=0,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          start_new_session=True)
        except OSError:
            self.chats.log(f'chat: {self.address}: the bridge did not start')
            self.end('bridge_exit')
            return
        os.set_blocking(self.child.stdin.fileno(), False)
        self.chats.log(f'chat: {self.address}: the bridge runs, pid {self.child.pid}')

    # -- one turn of the loop ------------------------------------------------
    def turn(self):
        """Wait for one event and handle it. While the session ends, the output of the bridge is read and dropped."""
        ws, child = self.ws, self.child
        ending = ws.closing or ws.ended
        exited = child is None or child.poll() is not None
        output = child.stdout if child and not child.stdout.closed and (ending or not ws.outbox) else None
        reads = [output] if output else []
        # Backpressure: a page that does not read cannot fill the memory with the answers of its pings.
        if not ws.ended and (ws.closing or len(ws.outbox) <= OUTPUT_BYTES):
            reads.append(ws.sock)
        writes = [ws.sock] if ws.outbox and not ws.ended else []
        if self.input and not ending:
            writes.append(child.stdin)
        readable, writable, _ = select.select(reads, writes, [], END_SECONDS if ending else TURN_SECONDS)
        if ws.sock in writable:
            ws.flush()
        if ws.sock in readable:
            ws.receive()
            self.frames()
        if output in readable:
            self.read(drop=ending)
        elif output and exited and not ending:
            self.end('bridge_exit')  # a process that the bridge left behind holds its output open
        # The state after this read: after a Close frame, no waiting byte goes to the bridge.
        if not (ws.closing or ws.ended):
            self.feed()
            self.times()

    def frames(self):
        """Each text frame that is a command goes to the bridge as one line; each other one gets `servr.error`."""
        for opcode, payload in self.ws.frames():
            if opcode == websocket.PONG:
                self.pong(payload)
            elif not command(payload):
                self.say('servr.error', reason='not_a_command')
            elif self.child is not None and not self.child.stdin.closed:
                self.input += payload + b'\n'
                self.feed()
                if len(self.input) > INPUT_BYTES:
                    self.end('bridge_exit')

    def feed(self):
        """Give the waiting input to the bridge, as much as its pipe takes now. Each time, the login session must still
        live: after its end, no byte goes, also none that waits already, and the socket ends."""
        if not self.input:
            return
        if not self.alive():
            self.input.clear()
            self.end('session_end')
            return
        try:
            del self.input[:os.write(self.child.stdin.fileno(), self.input)]
        except BlockingIOError:
            pass
        except OSError:  # the bridge closed its input
            self.input.clear()

    def read(self, drop):
        """Read the output of the bridge and send each whole line. The length counts before the line is whole, so a
        line with no end cannot fill the memory."""
        data = os.read(self.child.stdout.fileno(), READ_BYTES)
        if not data:
            self.child.stdout.close()
        if drop:
            return
        self.lines += data
        while not self.ws.closing:
            at = self.lines.find(b'\n', 0, LINE_BYTES)
            if at < 0:
                break
            line = bytes(self.lines[:at])
            del self.lines[:at + 1]
            try:
                line.decode('utf-8')
            except UnicodeDecodeError:  # no text frame can hold it
                self.end('bridge_exit')
                return
            self.ws.queue(websocket.TEXT, line)
        if len(self.lines) >= LINE_BYTES:
            self.end('line_too_long')
        elif not data:
            self.end('bridge_exit')

    def pong(self, payload):
        sent = self.pings.pop(payload, None)
        if sent is not None:
            self.pong_at = time.monotonic()
            self.pings = {key: value for key, value in self.pings.items() if value > sent}
            self.say('servr.rtt', ms=round((self.pong_at - sent) * 1000, 2))

    def times(self):
        now = time.monotonic()
        if self.chats.deadline is not None:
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
            self.ws.queue(websocket.PING, payload)

    # -- the end -------------------------------------------------------------
    def finish(self):
        """End the bridge: close its input, and kill it when it still runs after KILL_SECONDS. The close handshake of
        the socket has the same limit."""
        child, deadline = self.child, self.chats.deadline or time.monotonic() + KILL_SECONDS
        how = 'the end of its input'
        try:
            if child is not None:
                how = how if child.poll() is None else 'its own exit'
                child.stdin.close()
            while time.monotonic() < deadline and not (self.ws.ended and (child is None or child.poll() is not None)):
                if self.ws.ended:
                    self.ws.shut()
                self.turn()
        finally:
            if child is not None:
                if child.poll() is None:
                    how = 'kill'
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except OSError:
                        child.kill()
                try:
                    code = child.wait(timeout=KILL_SECONDS)
                except subprocess.TimeoutExpired:
                    code = None
                child.stdout.close()
                self.chats.log(f'chat: {self.address}: the bridge stopped by {how}, pid {child.pid}, code {code}')

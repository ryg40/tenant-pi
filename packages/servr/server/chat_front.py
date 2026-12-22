"""The Chatr section of servr: the inbox page of the local terminals of the Herdr app, the thread page of one terminal,
the read-only screen snapshot route, the PWA manifest/icons/service worker, and the WebSocket to the chat bridge.

The bridge is the program herdr-chat-bridge of the Herdr app, on the PATH of this server. Each open thread page has one
WebSocket, and each WebSocket has one bridge as its child process (`stream <address>`). The session is one loop in the
thread of its request: it sends each line of the bridge as one text frame, unchanged, and gives a frame of the page to
the bridge as one line when it is a command (COMMANDS); each other frame of the page gets `servr.error`. It adds only
its own frames `servr.hello` (the first), `servr.rtt`, `servr.error` and `servr.closed` (the last). The bridge and not
this module decides if a command is safe. A socket lives only as long as the login session of its handshake: the
session is checked at each ping, and before each write of a command to the bridge.

Each wait has a limit. The bridge gets the end of its input when its socket ends, and it is killed after KILL_SECONDS;
its place is free when it is gone. The log holds only the start and the stop of a bridge, and one line for each `question.answer` or `request.respond` that
goes to the bridge (its pane, a safe form of its `item` or `request_id`, and the route of the socket): never a line, a
decision, a frame, a screen snapshot or an environment value. The list page has one short child (`list`) for all requests (Terminals), and
the read-only screen fallback runs only `screen <address>` (Screens). Python 3 standard library only.
"""
import contextlib
import hashlib
import html
import json
import math
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import threading
import time
import unicodedata
import zlib

import artifactr_store as store_lib
import last_result
import push_front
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
UPDATED_AT_MAX = 8_640_000_000_000_000  # the last time of a JavaScript Date
# The error codes of the mode `list`. The list page shows no other code.
LIST_CODES = ('no_hc', 'no_core', 'hc_failed', 'hc_timeout', 'unsupported', 'old_node', 'usage', 'internal')
# The limits of the read-only mode `screen <address>`: at most SCREEN_SLOTS children at one time, 5 seconds and 512 KiB
# of JSON output (64 KiB of UTF-8 text can expand when JSON-escaped).
SCREEN_SLOTS = 4
SCREEN_SECONDS = 5
SCREEN_BYTES = 512 * 1024
SCREEN_CODES = ('other_machine', 'no_terminal', 'hc_timeout', 'too_large', 'stopped') + LIST_CODES
# A bridge that does not read keeps at most this much waiting input; then it ends. A page that does not read keeps at
# most this much waiting output; then its frames wait in its socket until the pong limit ends it.
INPUT_BYTES = 4 * FRAME_BYTES
OUTPUT_BYTES = 4 * LINE_BYTES
READ_BYTES = 64 * 1024
# A bridge child that ends with a code other than 0 gives one log line with the last line of its stderr: only the last
# STDERR_KEEP bytes stay, and the line has at most STDERR_CHARS characters, with no control characters.
STDERR_KEEP = 4096
STDERR_CHARS = 200
# The longest wait of one turn of the loop, and of one turn while the session ends.
TURN_SECONDS, END_SECONDS = 0.25, 0.05
# A terminal address: one or two parts, for example `t12` or `host/t12`. It is an argument of the bridge, so no part
# starts with `-`.
ADDRESS = r'(?P<address>(?=.{1,128}\Z)[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?)'
# Checked remote machine and coordinator address: `<machine>/t[0-9a-z]+`, machine `[a-z0-9-]{1,32}` (never starting with `-`).
REMOTE_MACHINE_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,31}', re.ASCII)
REMOTE_ADDRESS_RE = re.compile(r'(?=.{1,128}\Z)(?P<machine>[a-z0-9][a-z0-9-]{0,31})/t[0-9a-z]+', re.ASCII)
# The bound of a local coordinator address that a task row can name (the bridge field `coordinator`).
COORDINATOR_ADDRESS_RE = re.compile(r't[1-9][0-9a-z]{0,13}', re.ASCII)
LIST_PATH = '/chat'
PAGE_PREFIX = '/chat/t/'
PAGE_PATH = re.compile(PAGE_PREFIX + ADDRESS)
SCREEN_PAGE_PREFIX = '/chat/s/'
SCREEN_PAGE_PATH = re.compile(SCREEN_PAGE_PREFIX + ADDRESS)
SOCKET_PREFIX = '/chat/ws/'
SOCKET_PATH = re.compile(SOCKET_PREFIX + ADDRESS)
SCREEN_PREFIX = '/chat/screen/'
SCREEN_PATH = re.compile(SCREEN_PREFIX + ADDRESS)
API_PREFIX = '/chat/api/'
API_LIST_PATH = '/chat/api/list'
API_HELLO_PATH = '/chat/api/hello'
API_VERSION = 1
# Plain paths, also used as link values: the routes of servr_server.py compile them with re.escape.
MANIFEST_PATH = '/chat/manifest.webmanifest'
HOST_CSS_PATH = '/chat/host.css'
ICON_SVG_PATH = '/chat/icon.svg'
ICON_192_PATH = '/chat/icon-192.png'
ICON_512_PATH = '/chat/icon-512.png'
SW_PATH = '/chat/sw.js'
# The four themes of Chatr, matching THEME_CHOICES of servr_server.py.
CHAT_THEMES = (
    ('torch-light', 'Torch Light'),
    ('statue-light', 'Statue Light'),
    ('statue-dark', 'Statue Dark'),
    ('day', 'Fleet / Soft Day'),
)
COMMANDS = ('prompt.send', 'turn.stop', 'question.answer', 'request.respond')
# Commands permitted on publicOrigin (pre-S3b command set: prompts and Stop, never question.answer or request.respond).
PUBLIC_COMMANDS = ('prompt.send', 'turn.stop')
# Commands permitted on a socket admitted through the tailnet serve host (phone PWA: prompts, Stop, question answers and request responses).
TAILNET_COMMANDS = ('prompt.send', 'turn.stop', 'question.answer', 'request.respond')
# Bounds for servr's pre-bridge validation of `question.answer` and `request.respond` (the bridge checks again).
QUESTION_ANSWER_BYTES = 16 * 1024
QUESTION_MAX_QUESTIONS = 12
QUESTION_MAX_OPTIONS = 9
QUESTION_ID_BYTES = 128
QUESTION_ITEM_BYTES = 256
QUESTION_LABEL_BYTES = 1024
SAFE_INT_MAX = 9007199254740991
QUESTION_TOP_KEYS = frozenset({'type', 'id', 'item', 'answers'})
QUESTION_ANSWER_KEYS = frozenset({'question_index', 'selected', 'custom_text'})
REQUEST_RESPOND_KEYS = frozenset({'v', 'type', 'id', 'request_id', 'session', 'decision'})
REQUEST_DECISIONS = frozenset({'accept', 'decline'})
# A request.respond frame names no method. Apply the same bounds to all question answers (contract B3).
# The bridge checks the open request, labels and selection mode.
PI_MAX_QUESTIONS = PI_MAX_LABELS = 4
PI_LABEL_CHARS, PI_TEXT_CHARS = 256, 2000
# Each C0 character but tab and new line, DEL and C1 can drive the terminal. A label holds no tab and no new line.
PI_BAD_TEXT_RE = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')
PI_BAD_LABEL_RE = re.compile(r'[\x00-\x1f\x7f-\x9f]')
# A token that the log line of a sent `question.answer` or `request.respond` holds as it is; each other one goes there as a hash.
LOG_ITEM = re.compile(r'[A-Za-z0-9_.:-]{1,128}')
# The variables of the bridge beside those of walkr_front.child_env: the language, and the places where the bridge
# finds the sessions and the Herdr app.
NAMES = ('LANG', 'LANGUAGE', 'CLAUDE_CONFIG_DIR', 'PI_CODING_AGENT_DIR', 'HC_SOCKET', 'HERDR_APP_HOME')
# The extra head scripts of the inbox page, the thread page and the screen-only page. Styles and chat-theme.js live in
# CHAT_PAGE_HEAD.
INBOX_HEAD = '<script type="module" src="/static/chat-inbox.js"></script>\n'
HEAD = ('<script defer src="/static/vendor/marked.umd.js"></script>\n'
        '<script type="module" src="/static/chat.js"></script>\n')
SCREEN_HEAD = '<script type="module" src="/static/chat-screen.js"></script>\n'
# Minimal service worker for Android Chrome PWA installability and Web Push notifications.
# Stores no cache and no pane text.
SW_JS = (
    b'// Chatr service worker for Android Chrome PWA installability and Web Push notifications.\n'
    b'// Stores no cache and no pane text.\n'
    b'// Android drops new notifications once an app has 50 open; cap open notifications well below 50.\n'
    b'const MAX_OPEN = 20;\n'
    b'self.addEventListener("install", () => self.skipWaiting());\n'
    b'self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));\n'
    b'self.addEventListener("push", (event) => {\n'
    b'  let title = "Herdr";\n'
    b'  let body = "";\n'
    b'  let tag = "";\n'
    b'  if (event.data) {\n'
    b'    try {\n'
    b'      const data = event.data.json();\n'
    b'      if (data && typeof data === "object") {\n'
    b'        if (typeof data.title === "string" && data.title) title = data.title;\n'
    b'        if (typeof data.body === "string") body = data.body;\n'
    b'        if (typeof data.tag === "string" && data.tag.length <= 128) tag = data.tag;\n'
    b'      }\n'
    b'    } catch {\n'
    b'      // Ignore malformed push payloads.\n'
    b'    }\n'
    b'  }\n'
    b'  const options = tag ? { body, tag, renotify: true } : { body };\n'
    b'  event.waitUntil((async () => {\n'
    b'    try {\n'
    b'      const open = await self.registration.getNotifications();\n'
    b'      const others = tag ? open.filter((n) => n.tag !== tag) : open.slice();\n'
    b'      if (others.length >= MAX_OPEN) {\n'
    b'        const ts = (n) => (typeof n.timestamp === "number" && Number.isFinite(n.timestamp) ? n.timestamp : 0);\n'
    b'        others.sort((a, b) => ts(a) - ts(b));\n'
    b'        const drop = others.length - MAX_OPEN + 1;\n'
    b'        for (let i = 0; i < drop; i += 1) {\n'
    b'          try {\n'
    b'            others[i].close();\n'
    b'          } catch {\n'
    b'            // Ignore close failures on individual notifications.\n'
    b'          }\n'
    b'        }\n'
    b'      }\n'
    b'    } catch {\n'
    b'      // Ignore cleanup failures so the new notification still shows.\n'
    b'    }\n'
    b'    await self.registration.showNotification(title, options);\n'
    b'  })());\n'
    b'});\n'
    b'// A tap opens the oldest open item at that moment, not the item of the notification: a Chatr page that is open\n'
    b'// gets the message chat.oldest and moves there (chat-oldest.js), unless a draft or a send could be lost; else\n'
    b'// a new window opens /chat, whose cold start moves there.\n'
    b'self.addEventListener("notificationclick", (event) => {\n'
    b'  event.notification.close();\n'
    b'  event.waitUntil((async () => {\n'
    b'    const targetUrl = new URL("/chat", self.location.origin).href;\n'
    b'    const list = await self.clients.matchAll({ type: "window", includeUncontrolled: true });\n'
    b'    for (const client of list) {\n'
    b'      try {\n'
    b'        const url = new URL(client.url);\n'
    b'        if (url.origin === self.location.origin\n'
    b'            && (url.pathname === "/chat" || url.pathname.startsWith("/chat/"))) {\n'
    b'          if ("focus" in client) {\n'
    b'            await client.focus();\n'
    b'            client.postMessage({ type: "chat.oldest" });\n'
    b'            return;\n'
    b'          }\n'
    b'        }\n'
    b'      } catch {\n'
    b'        // Ignore unparseable client URLs.\n'
    b'      }\n'
    b'    }\n'
    b'    if (self.clients.openWindow) {\n'
    b'      await self.clients.openWindow(targetUrl);\n'
    b'    }\n'
    b'  })());\n'
    b'});\n'
)
# The icons of the Chatr pages, as symbols that chat.js, chat-cards.js and chat-inbox.js name. No session text is here.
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
    '<symbol id="back" viewBox="0 0 24 24"><path d="M15 18l-6-6 6-6"/></symbol>'
    '<symbol id="ext" viewBox="0 0 24 24"><path d="M7 17L17 7M9 7h8v8"/></symbol>'
    '<symbol id="palette" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/>'
    '<path d="M12 3.5a8.5 8.5 0 0 0 0 17z" fill="currentColor" stroke="none"/></symbol>'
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
    '</defs></svg>'
)
MISSING = ('<p id="missing"{hidden}>The Herdr chat bridge is not installed. The command '
           '<code>scripts/mods-local install --with-chat-bridge</code> of the Herdr app (the repository <code>tenant-herdr</code>) '
           f'writes the launcher <code>{PROGRAM}</code>.</p>')
AGENT_LABELS = {'claude-code': 'Claude Code', 'pi': 'Pi'}
STATE_LABELS = {'blocked': 'Waiting', 'working': 'Working', 'idle': 'Idle', 'done': 'Done', 'error': 'Error'}
# Fixed badges of a blocked row whose bridge `kind` needs the terminal. Such a row gets no question slot, so no peek.
TERMINAL_KIND_BADGES = {'permission': 'Needs permission in terminal', 'auth': 'Needs login in terminal'}
REQUEST_ID_RE = re.compile(r'[A-Za-z0-9._-]{1,128}', re.ASCII)
REQUEST_SESSION_RE = re.compile(r'[A-Za-z0-9-]{1,128}', re.ASCII)
REQUEST_ISO_RE = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', re.ASCII)
ROLE_RE = re.compile(r'[A-Za-z0-9._-]{1,64}', re.ASCII)
REQUEST_METHODS = frozenset({'hook', 'keys', 'terminal'})
REQUEST_STATES = frozenset({'current', 'unknown', 'unavailable'})
REQUEST_TOOL_MAX, REQUEST_ARG_MAX, REQUEST_SUMMARY_MAX, REQUEST_BYTES_MAX = 128, 2000, 128, 16 * 1024
QUESTION_FALLBACK_SUMMARIES = frozenset({
    'Question waiting in terminal',
    'Question exceeds mobile limits; answer in terminal',
})
BAD_TOOL_RE = re.compile(r'[\x00-\x1f\x7f]')
BAD_ARG_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
# v1 inbox state order within a space: blocked first, then working, then idle, then the rest (bridge list order breaks
# ties; sorting by most recent waits for a timestamp field in the bridge `list` contract).
STATE_RANK = {'blocked': 0, 'working': 1, 'idle': 2}

# Cache for scanline-rendered PNG icons: (size, theme_color, icon_tint) -> bytes.
_PNG_CACHE = {}
_PNG_LOCK = threading.Lock()


def _theme_controls(include_push=False):
    """The shared A-/A+ text-size control and 4-theme popover button for the Chatr phone header.

    On the inbox page (`include_push=True`), the header menu also holds one Notifications switch.
    """
    choices = (
        '<button type="button" class="theme-choice" data-theme-choice="auto" aria-pressed="false">'
        '<span class="theme-swatch swatch-auto" aria-hidden="true"></span>'
        '<span class="theme-choice-text"><b>Auto (Phone)</b><small>Torch Light / Statue Dark</small></span>'
        '</button>'
        + ''.join(
            f'<button type="button" class="theme-choice" data-theme-choice="{value}" aria-pressed="false">'
            f'<span class="theme-swatch swatch-{value}" aria-hidden="true"></span>'
            f'<span class="theme-choice-text"><b>{html.escape(label)}</b></span></button>'
            for value, label in CHAT_THEMES
        )
    )
    push_block = (
        '<div class="menu-sep" aria-hidden="true"></div>'
        '<div id="push-control" class="push-control" data-push-control>'
        '<button id="push-toggle" type="button" class="push-switch-row" role="switch" aria-checked="false" disabled>'
        '<span class="push-switch-text"><b>Notifications</b><small id="push-status">Checking...</small></span>'
        '<span class="switch-track" aria-hidden="true"><span class="switch-thumb"></span></span>'
        '</button>'
        '</div>'
    ) if include_push else ''
    menu_label = 'Theme and notifications' if include_push else 'Theme'
    return (
        '<div class="theme-pop-wrap">'
        '<button type="button" class="icon-btn" data-theme-toggle popovertarget="chat-theme-menu" '
        f'aria-controls="chat-theme-menu" aria-label="{menu_label}" title="{menu_label}">'
        '<svg class="i" aria-hidden="true"><use href="#palette"/></svg></button>'
        f'<div id="chat-theme-menu" class="theme-pop" popover="auto" role="region" aria-label="{menu_label}" hidden>'
        f'{choices}{push_block}</div>'
        '</div>'
        '<div class="size-ctrl" role="group" aria-label="Text size">'
        '<button class="size-btn" type="button" data-size-dec aria-label="Smaller text">A&minus;</button>'
        '<span class="size-sep" aria-hidden="true"></span>'
        '<button class="size-btn plus" type="button" data-size-inc aria-label="Larger text">A+</button>'
        '</div>'
    )


# The thread page. chat.js fills each part with an id; with no script the page shows the address and the start line.
# The thread scrolls in #scroll. The read-only screen fallback lives in #screen-panel. #owner-rail-drawer-slot reserves
# the mount point for ticket S3b.
THREAD = (
    '<div id="chat" class="chat chat-thread-view" data-address="{address}" data-host-name="{host_name}" '
    'data-remote-machine="{remote_machine}" data-tailnet="{tailnet}" data-rail-enabled="{rail_enabled}" '
    'data-allow-stop="{allow_stop}" data-allow-question-answer="{allow_question_answer}" data-queue="{queue}">\n'
    + ICONS + '\n'
    '<header class="head app-head">\n'
    '<a class="back-btn" href="/chat" aria-label="Back to inbox">'
    '<svg class="i" aria-hidden="true"><use href="#back"/></svg><span>Inbox</span></a>\n'
    '<div class="who thread-who">'
    '<b><span id="agent">{address}</span><span id="model" class="model"></span></b>'
    '<small class="thread-sub"><span id="state" class="state" role="status" data-state="none">'
    '<i class="dot"></i><span id="state-text">No state</span></span>'
    '<span class="sub-sep" aria-hidden="true">&middot;</span>'
    '<span id="where">{where}</span></small></div>\n'
    '<span class="gap"></span>\n'
    '<span id="needs" class="needs" hidden></span>\n'
    '<span id="live" class="link" data-link="connecting"><svg class="i" aria-hidden="true">'
    '<use href="#signal"/></svg><span id="live-text">Connecting</span></span>\n'
    '{screen_btn}'
    + _theme_controls() + '\n'
    '</header>\n'
    '<div id="owner-rail-drawer-slot" class="owner-rail-drawer-slot" data-rail-ws="/chat/rail/ws" '
    'data-rail-enabled="{rail_enabled}" hidden></div>\n'
    '<div id="scroll" class="scroll" tabindex="-1">\n'
    '<div class="col thread">\n{missing}\n'
    '<p id="earlier" class="earlier" hidden></p>\n'
    '<p id="loading" class="loading" role="status">The page starts.</p>\n'
    '<div id="thread" class="turns" aria-live="polite"></div>\n'
    '<div id="requests" class="requests" aria-live="polite"></div>\n'
    '<p id="waiting-ask" class="waiting-ask" role="status" hidden></p>\n'
    '<p id="problem" class="problem" role="status" hidden></p>\n'
    '<p id="ended" class="ended" role="status" hidden></p>\n'
    '<div class="corner" tabindex="-1"><button id="to-end" class="to-end" type="button" '
    'aria-label="Go to the end of the chat" title="Go to the end of the chat" hidden>'
    '<svg class="i" aria-hidden="true"><use href="#up"/></svg></button></div>\n'
    '</div>\n'
    '</div>\n'
    '<div class="dock"><div class="col"><div id="place" class="place"></div></div></div>\n'
    '{screen_panel}'
    '</div>'
)
THREAD_SCREEN_BTN = (
    '<button id="screen-btn" class="head-btn" type="button" aria-controls="screen-panel" aria-expanded="false" '
    'title="Read-only screen snapshot">'
    '<svg class="i" aria-hidden="true"><use href="#term"/></svg><span>Screen</span></button>\n'
)
THREAD_SCREEN_PANEL = (
    '<section id="screen-panel" class="screen-panel" aria-label="Read-only screen snapshot" hidden>\n'
    '<div class="screen-bar">'
    '<button id="screen-close" class="screen-btn" type="button">'
    '<svg class="i" aria-hidden="true"><use href="#back"/></svg><span>Thread</span></button>'
    '<div class="screen-meta"><b>Screen</b><span class="mono">{address}</span>'
    '<span class="ro-pill">Read-only</span></div>'
    '<button id="screen-refresh" class="screen-btn primary" type="button">'
    '<svg class="i" aria-hidden="true"><use href="#again"/></svg><span>Refresh</span></button>'
    '</div>\n'
    '<p id="screen-cut" class="screen-note" hidden>Only the end of the screen is shown (64 KiB limit).</p>\n'
    '<p id="screen-status" class="screen-status" role="status" hidden></p>\n'
    '<pre id="screen-text" class="screen-pre" tabindex="0"></pre>\n'
    '</section>\n'
)
# Standalone screen-only page for panes with `chat: "none"`. Loads only chat-screen.js: no WebSocket, no `stream`.
SCREEN_PAGE = (
    '<div id="chat" class="chat chat-screen-only" data-address="{address}" data-host-name="{host_name}" '
    'data-screen-only="true">\n' + ICONS + '\n'
    '<header class="head app-head">\n'
    '<a class="back-btn" href="/chat" aria-label="Back to inbox">'
    '<svg class="i" aria-hidden="true"><use href="#back"/></svg><span>Inbox</span></a>\n'
    '<div class="screen-meta"><b>Screen</b><span class="mono">{address}</span>'
    '<span class="ro-pill">Read-only</span></div>\n'
    '<button id="screen-refresh" class="screen-btn primary" type="button">'
    '<svg class="i" aria-hidden="true"><use href="#again"/></svg><span>Refresh</span></button>\n'
    + _theme_controls() + '\n'
    '</header>\n'
    '<p id="screen-cut" class="screen-note" hidden>Only the end of the screen is shown (64 KiB limit).</p>\n'
    '<p id="screen-status" class="screen-status" role="status" hidden></p>\n'
    '<pre id="screen-text" class="screen-pre" tabindex="0"></pre>\n'
    '</div>'
)


def program():
    """The path of the bridge on the PATH of this process, or None. Each call looks again, so an install shows with no
    restart."""
    return shutil.which(PROGRAM, path=os.environ.get('PATH', ''))


def missing_line():
    """The line of `servr status` when the server does not list the section."""
    return (f'chat: no section Chatr: {PROGRAM} is not on the PATH of the server; to install it, run '
            'scripts/mods-local install --with-chat-bridge in a checkout of the Herdr app')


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


class Stderr:
    """The stderr pipe of one bridge child, read to its end in a daemon thread, so a child that writes much stderr never
    waits on a full pipe. Only the last STDERR_KEEP bytes stay."""

    def __init__(self, child):
        self.child, self.pipe, self.data, self.killed = child, child.stderr, bytearray(), False
        self.thread = threading.Thread(target=self.drain, daemon=True)
        self.thread.start()

    def drain(self):
        try:
            for chunk in iter(lambda: self.pipe.read(READ_BYTES), b''):
                self.data += chunk
                del self.data[:-STDERR_KEEP]
        except (OSError, ValueError):
            pass
        finally:
            self.pipe.close()

    def kill(self):
        """servr kills the child and its process group. Its end is then no failure of the bridge."""
        self.killed = True
        try:
            os.killpg(self.child.pid, signal.SIGKILL)
        except OSError:
            self.child.kill()

    def failed(self, log, name, code):
        """One log line when the child ended by itself with a code other than 0 (None: not known, no line)."""
        if code in (0, None) or self.killed:
            return
        self.thread.join(KILL_SECONDS)
        lines = [''.join(char for char in line if unicodedata.category(char) not in ('Cc', 'Cf')).strip()
                 for line in bytes(self.data).decode('utf-8', 'replace').splitlines()]
        last = next((line for line in reversed(lines) if line), '')[:STDERR_CHARS]
        log(f'chat: {name}: the bridge failed, code {code}' + (f': {last}' if last else ''))


# ---------------------------------------------------------------------------
# PWA manifest, host tint stylesheet, SVG/PNG icons
# ---------------------------------------------------------------------------
def _hex_rgb(value):
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def _rgb_hex(r, g, b):
    return f'#{max(0, min(255, round(r))):02x}{max(0, min(255, round(g))):02x}{max(0, min(255, round(b))):02x}'


def _mix(rgb, target, amount):
    return tuple(c + (t - c) * amount for c, t in zip(rgb, target))


def _luminance(rgb):
    def channel(v):
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def host_css_bytes(pwa):
    """The small CSS sheet `/chat/host.css` with validated host band and tint colors (safe under `style-src 'self'`)."""
    band = pwa['theme_color']
    tint = pwa['icon_tint']
    rgb = _hex_rgb(band)
    dark = _luminance(rgb) < 0.35
    soft = _rgb_hex(*_mix(rgb, (255, 255, 255) if dark else (0, 0, 0), 0.14))
    line = _rgb_hex(*_mix(rgb, (0, 0, 0), 0.24 if dark else 0.18))
    ink = '#ffffff' if dark else '#1a1446'
    muted = '#d9e8ea' if dark else '#4d515c'
    border = 'rgba(255,255,255,0.24)' if dark else 'rgba(26,20,70,0.22)'
    css = (
        ':root {\n'
        f'  --host-band: {band};\n'
        f'  --host-band-soft: {soft};\n'
        f'  --host-band-line: {line};\n'
        f'  --host-band-ink: {ink};\n'
        f'  --host-band-muted: {muted};\n'
        f'  --host-band-border: {border};\n'
        f'  --host-tint: {tint};\n'
        '}\n'
    )
    return css.encode('utf-8')


def manifest_bytes(pwa):
    """The Web App Manifest JSON bytes for this host's Chatr PWA."""
    name = pwa['name']
    color = pwa['theme_color']
    doc = {
        'id': LIST_PATH,
        'name': name,
        'short_name': name,
        'start_url': LIST_PATH,
        'scope': LIST_PATH,
        'display': 'standalone',
        'background_color': color,
        'theme_color': color,
        'icons': [
            {'src': ICON_192_PATH, 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': ICON_512_PATH, 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': ICON_512_PATH, 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
            {'src': ICON_SVG_PATH, 'sizes': 'any', 'type': 'image/svg+xml', 'purpose': 'any'},
        ],
    }
    return (json.dumps(doc, indent=2) + '\n').encode('utf-8')


def icon_svg_bytes(pwa):
    """A tinted SVG app icon using the host's theme color and icon tint."""
    band, tint = pwa['theme_color'], pwa['icon_tint']
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
        f'<rect width="128" height="128" rx="28" fill="{band}"/>'
        f'<rect x="10" y="10" width="108" height="108" rx="20" fill="none" stroke="{tint}" stroke-opacity="0.35" stroke-width="3"/>'
        f'<g transform="translate(16 14) scale(4)" fill="{tint}" stroke="{tint}">'
        '<path d="M12 22.5V8" fill="none" stroke-width="1.8" stroke-linecap="round"/>'
        '<g stroke="none">'
        '<ellipse cx="12" cy="3.6" rx="2" ry="2.6"/>'
        '<ellipse cx="8.6" cy="7.4" rx="1.9" ry="2.7" transform="rotate(-32 8.6 7.4)"/>'
        '<ellipse cx="15.4" cy="7.4" rx="1.9" ry="2.7" transform="rotate(32 15.4 7.4)"/>'
        '<ellipse cx="8.2" cy="12.4" rx="1.9" ry="2.7" transform="rotate(-38 8.2 12.4)"/>'
        '<ellipse cx="15.8" cy="12.4" rx="1.9" ry="2.7" transform="rotate(38 15.8 12.4)"/>'
        '<ellipse cx="8.6" cy="17.2" rx="1.6" ry="2.3" transform="rotate(-44 8.6 17.2)"/>'
        '<ellipse cx="15.4" cy="17.2" rx="1.6" ry="2.3" transform="rotate(44 15.4 17.2)"/>'
        '</g></g></svg>'
    )
    return svg.encode('utf-8')


def _png_chunk(kind, data):
    return struct.pack('!I', len(data)) + kind + data + struct.pack('!I', zlib.crc32(kind + data) & 0xFFFFFFFF)


def _ellipse_span(y, cx, cy, rx, ry, deg):
    """Horizontal span (x0, x1) of a rotated ellipse at scanline y, or None."""
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    dy = y - cy
    inv_rx2, inv_ry2 = 1.0 / (rx * rx), 1.0 / (ry * ry)
    a = c * c * inv_rx2 + s * s * inv_ry2
    b = 2.0 * dy * c * s * (inv_rx2 - inv_ry2)
    k = dy * dy * (s * s * inv_rx2 + c * c * inv_ry2) - 1.0
    disc = b * b - 4.0 * a * k
    if disc < 0.0:
        return None
    root = math.sqrt(disc)
    return cx + (-b - root) / (2.0 * a), cx + (-b + root) / (2.0 * a)


def icon_png_bytes(size, pwa):
    """Generate a valid RGB PNG icon (192 or 512) tinted with the host's theme color and icon tint, cached in memory."""
    key = (size, pwa['theme_color'], pwa['icon_tint'])
    with _PNG_LOCK:
        cached = _PNG_CACHE.get(key)
    if cached is not None:
        return cached
    bg = bytes(_hex_rgb(pwa['theme_color']))
    fg = bytes(_hex_rgb(pwa['icon_tint']))
    ring = bytes(round(c) for c in _mix(_hex_rgb(pwa['theme_color']), _hex_rgb(pwa['icon_tint']), 0.35))
    # Sprig geometry in 24x24 icon units mapped into the safe maskable inner box (72% centered).
    scale = (size * 0.70) / 24.0
    ox = (size - 24.0 * scale) / 2.0
    oy = (size - 24.0 * scale) / 2.0
    ellipses = (
        (12.0, 3.6, 2.0, 2.6, 0.0),
        (8.6, 7.4, 1.9, 2.7, -32.0),
        (15.4, 7.4, 1.9, 2.7, 32.0),
        (8.2, 12.4, 1.9, 2.7, -38.0),
        (15.8, 12.4, 1.9, 2.7, 38.0),
        (8.6, 17.2, 1.6, 2.3, -44.0),
        (15.4, 17.2, 1.6, 2.3, 44.0),
    )
    stem_x0 = max(0, int(ox + (12.0 - 0.9) * scale))
    stem_x1 = min(size, int(math.ceil(ox + (12.0 + 0.9) * scale)))
    stem_y0 = int(oy + 7.8 * scale)
    stem_y1 = int(oy + 22.5 * scale)
    pad = max(4, size // 12)
    bw = max(2, size // 48)
    raw = bytearray()
    blank = bg * size
    for y in range(size):
        row = bytearray(blank)
        # Subtle inner frame in maskable-safe inset.
        if pad <= y < pad + bw or size - pad - bw <= y < size - pad:
            row[pad * 3:(size - pad) * 3] = ring * (size - 2 * pad)
        elif pad <= y < size - pad:
            row[pad * 3:(pad + bw) * 3] = ring * bw
            row[(size - pad - bw) * 3:(size - pad) * 3] = ring * bw
        # Central stem.
        if stem_y0 <= y <= stem_y1 and stem_x1 > stem_x0:
            row[stem_x0 * 3:stem_x1 * 3] = fg * (stem_x1 - stem_x0)
        # Sprig leaves via exact scanline spans.
        uy = (y + 0.5 - oy) / scale
        for cx, cy, rx, ry, deg in ellipses:
            span = _ellipse_span(uy, cx, cy, rx, ry, deg)
            if span is not None:
                x0 = max(0, int(math.floor(ox + span[0] * scale)))
                x1 = min(size, int(math.ceil(ox + span[1] * scale)))
                if x1 > x0:
                    row[x0 * 3:x1 * 3] = fg * (x1 - x0)
        raw.append(0)  # PNG filter type 0 (None)
        raw.extend(row)
    ihdr = struct.pack('!IIBBBBB', size, size, 8, 2, 0, 0, 0)
    png = (b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', ihdr)
           + _png_chunk(b'IDAT', zlib.compress(bytes(raw), 6)) + _png_chunk(b'IEND', b''))
    with _PNG_LOCK:
        if len(_PNG_CACHE) >= 16:
            _PNG_CACHE.clear()
        _PNG_CACHE[key] = png
    return png


# ---------------------------------------------------------------------------
# Thread page and Inbox page rendering
# ---------------------------------------------------------------------------
def page(address, pwa=None, rail_enabled=False, allow_stop=True, allow_screen=True, allow_question_answer=True,
         remote_machine=None, tailnet=False, queue_enabled=False):
    """(head, body) of the thread page. With no bridge, the page says so and loads no script. `queue_enabled`: the
    page follows the open queue (/chat/queue, queue_front.py) and moves to the oldest open item."""
    pwa = pwa or store_lib.CHAT_PWA_DEFAULTS
    if program() is None:
        return '', MISSING.format(hidden='')
    remote = is_remote_address(address) or bool(remote_machine)
    machine = (remote_machine if isinstance(remote_machine, str) and REMOTE_MACHINE_RE.fullmatch(remote_machine)
               else (remote_address_machine(address) or ''))
    # A remote thread has no screen panel. Its composer, Stop and answers follow the bridge `hello`, as on a local
    # thread, under the same origin flags.
    if remote:
        allow_screen = False
    addr_html = html.escape(address)
    machine_html = html.escape(machine)
    where_html = machine_html if machine else html.escape(pwa['name'])
    return HEAD, THREAD.format(
        address=addr_html,
        host_name=html.escape(pwa['name']),
        where=where_html,
        remote_machine=machine_html,
        tailnet='true' if tailnet else 'false',
        rail_enabled='true' if rail_enabled else 'false',
        allow_stop='true' if allow_stop else 'false',
        allow_question_answer='true' if allow_question_answer else 'false',
        queue='true' if queue_enabled else 'false',
        screen_btn=THREAD_SCREEN_BTN if allow_screen else '',
        screen_panel=THREAD_SCREEN_PANEL.format(address=addr_html) if allow_screen else '',
        missing=MISSING.format(hidden=' hidden'),
    )


def screen_page(address, pwa=None):
    """(head, body) of the read-only screen-only page for panes with `chat: "none"`. Starts no WebSocket or stream."""
    pwa = pwa or store_lib.CHAT_PWA_DEFAULTS
    if program() is None:
        return '', MISSING.format(hidden='')
    return SCREEN_HEAD, SCREEN_PAGE.format(
        address=html.escape(address),
        host_name=html.escape(pwa['name']),
    )


def _safe_str(value):
    """One text of the list as UTF-8 safe string (lone surrogates replaced), else ''."""
    return value.encode('utf-8', 'replace').decode('utf-8') if isinstance(value, str) else ''


def shown(value):
    """One text of the list as HTML. It is the text of another program; a lone surrogate has no UTF-8 form."""
    return html.escape(_safe_str(value))


def is_remote_address(address):
    """True when `address` names another machine (contains `/`)."""
    return isinstance(address, str) and '/' in address


def remote_address_machine(address):
    """The validated machine name of a checked remote address `<machine>/t[0-9a-z]+`, else None."""
    if not isinstance(address, str):
        return None
    match = REMOTE_ADDRESS_RE.fullmatch(address)
    return match.group('machine') if match else None


def is_local_terminal(terminal):
    """True when `terminal` belongs to this host (machine is null/empty and address has no machine prefix)."""
    machine = terminal.get('machine')
    if machine not in (None, ''):
        return False
    address = terminal.get('address')
    if isinstance(address, str) and '/' in address:
        return False
    return True


def is_remote_coordinator(terminal):
    """True when `terminal` is a checked remote coordinator row: non-local, role `coordinator`, valid machine name and
    `<machine>/t[0-9a-z]+` address matching that machine."""
    if not isinstance(terminal, dict) or is_local_terminal(terminal):
        return False
    if terminal.get('role') != 'coordinator':
        return False
    machine = terminal.get('machine')
    if not isinstance(machine, str) or REMOTE_MACHINE_RE.fullmatch(machine) is None:
        return False
    return remote_address_machine(terminal.get('address')) == machine


def _space_name(terminal):
    raw = _safe_str(terminal.get('space')).strip()
    return raw or None


def _coordinator_links(local):
    """Map the list index of each linked local row to the list index of its coordinator row. The bridge field
    `coordinator` counts only when it is the address of a local row with `role` `coordinator` and the row itself is no
    coordinator; any other value counts as null. A coordinator row whose address does not match
    `COORDINATOR_ADDRESS_RE` is no target. Display only: no permission, send or answer reads it."""
    coordinators = {}
    for idx, term in local:
        address = term.get('address')
        if (term.get('role') == 'coordinator' and isinstance(address, str)
                and COORDINATOR_ADDRESS_RE.fullmatch(address)):
            coordinators.setdefault(address, idx)
    links = {}
    for idx, term in local:
        value = term.get('coordinator')
        if term.get('role') == 'coordinator' or not isinstance(value, str):
            continue
        if value in coordinators:
            links[idx] = coordinators[value]
    return links


def _short_cwd(cwd):
    if not isinstance(cwd, str) or not cwd.strip():
        return ''
    parts = [part for part in cwd.rstrip('/').split('/') if part]
    return '/'.join(parts[-2:]) if len(parts) >= 2 else (parts[-1] if parts else cwd)


def _state_pills(state, has_chat):
    """Derived state pills `[{"tone": ..., "label": ...}]` shared by the HTML inbox and SV1 JSON."""
    if not has_chat and state == 'working':
        return [{'tone': 'working', 'label': STATE_LABELS[state]}, {'tone': 'idle', 'label': 'No chat'}]
    if not has_chat and state != 'blocked':
        return [{'tone': 'idle', 'label': 'No chat'}]
    if state in STATE_LABELS:
        tone = 'waiting' if state == 'blocked' else ('working' if state == 'working' else ('error' if state == 'error' else 'idle'))
        return [{'tone': tone, 'label': STATE_LABELS[state]}]
    return [{'tone': 'idle', 'label': 'Idle'}]


def _utf8_ok(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeEncodeError:
        return False


def _clip_summary(value, fallback):
    cleaned = re.sub(r'[\x00-\x1f\x7f\s]+', ' ', value).strip()
    if not cleaned:
        return fallback
    return cleaned if len(cleaned) <= REQUEST_SUMMARY_MAX else cleaned[:REQUEST_SUMMARY_MAX - 1] + '…'


def _sanitize_questions(raw):
    if not isinstance(raw, list) or len(raw) > QUESTION_MAX_QUESTIONS:
        return None
    out = []
    for q in raw:
        if not isinstance(q, dict):
            return None
        q_text, header, multi = q.get('question'), q.get('header'), q.get('multi_select', False)
        if (not isinstance(q_text, str) or not 0 < len(q_text) <= 2000 or '\x00' in q_text or not _utf8_ok(q_text)
                or (header is not None and (not isinstance(header, str) or len(header) > 128 or '\x00' in header or not _utf8_ok(header)))
                or not isinstance(multi, bool)):
            return None
        raw_opts = q.get('options')
        if not isinstance(raw_opts, list) or not 1 <= len(raw_opts) <= QUESTION_MAX_OPTIONS:
            return None
        opts = []
        for opt in raw_opts:
            if not isinstance(opt, dict):
                return None
            label, desc = opt.get('label'), opt.get('description')
            if (not _valid_text(label, QUESTION_LABEL_BYTES)
                    or (desc is not None and (not isinstance(desc, str) or len(desc) > 1000 or '\x00' in desc or not _utf8_ok(desc)))):
                return None
            opts.append({'label': label, 'description': desc})
        out.append({'question': q_text, 'header': header, 'multi_select': multi, 'options': opts})
    return out


def _sanitize_request(req, row_kind):
    """Validate and allow-list one `request.open` entry for the inbox. Never returns permission `arg`."""
    if not isinstance(req, dict):
        return None
    req_kind = req.get('kind')
    if (type(req.get('v')) is not int or req.get('v') != 1 or req.get('type') != 'request.open'
            or req_kind not in push_front.BLOCKED_KINDS
            or (row_kind is not None and req_kind != row_kind)
            or (row_kind is None and req_kind != 'question')
            or req.get('status') not in ('pending', 'unknown')
            or req.get('method') not in REQUEST_METHODS
            or req.get('ui_visible', True) is not True):
        return None
    req_id, session, expires_at = req.get('id'), req.get('session'), req.get('expires_at')
    if (not isinstance(req_id, str) or REQUEST_ID_RE.fullmatch(req_id) is None
            or (session is not None and (not isinstance(session, str) or REQUEST_SESSION_RE.fullmatch(session) is None))
            or (expires_at is not None and (not isinstance(expires_at, str) or REQUEST_ISO_RE.fullmatch(expires_at) is None))):
        return None
    raw_summary = req.get('summary')
    if raw_summary is not None and (not isinstance(raw_summary, str) or len(raw_summary) > REQUEST_SUMMARY_MAX
                                    or BAD_TOOL_RE.search(raw_summary) or not _utf8_ok(raw_summary)):
        return None
    raw_resp = req.get('respond')
    if raw_resp is not None and not isinstance(raw_resp, dict):
        return None
    raw_dec = raw_resp.get('decisions', []) if raw_resp else []
    raw_ft = raw_resp.get('free_text', False) if raw_resp else False
    if not isinstance(raw_dec, list) or not isinstance(raw_ft, bool):
        return None
    decisions = list(dict.fromkeys(d for d in raw_dec if isinstance(d, str) and d in REQUEST_DECISIONS))
    respond = {'decisions': decisions, 'free_text': raw_ft}
    try:
        if len(json.dumps(req, ensure_ascii=False).encode('utf-8')) > REQUEST_BYTES_MAX:
            return None
    except (TypeError, ValueError):
        return None
    base = {'v': 1, 'type': 'request.open', 'id': req_id, 'session': session,
            'kind': req_kind, 'status': req['status'], 'method': req['method'],
            'respond': respond, 'expires_at': expires_at}
    if req_kind == 'permission':
        tool, arg, arg_truncated = req.get('tool'), req.get('arg'), req.get('arg_truncated')
        if tool is not None and (not isinstance(tool, str) or not tool or len(tool) > REQUEST_TOOL_MAX
                                 or BAD_TOOL_RE.search(tool) or not _utf8_ok(tool)):
            return None
        if arg is not None and (not isinstance(arg, str) or len(arg) > REQUEST_ARG_MAX
                                or BAD_ARG_RE.search(arg) or not _utf8_ok(arg)):
            return None
        if arg_truncated is not None and not isinstance(arg_truncated, bool):
            return None
        summary = _clip_summary(f'Permission requested for {tool}', 'Permission requested') if tool else 'Permission needed in terminal'
        return {**base, 'summary': summary, 'tool': tool, 'arg_truncated': arg_truncated, 'questions': []}
    if req_kind == 'auth':
        return {**base, 'summary': 'Login needed in terminal', 'questions': []}
    questions = _sanitize_questions(req.get('questions', []))
    if questions is None:
        return None
    summary = (_clip_summary(questions[0]['question'], 'Question waiting') if questions
               else (raw_summary if raw_summary in QUESTION_FALLBACK_SUMMARIES else 'Question waiting in terminal'))
    out = {**base, 'summary': summary, 'questions': questions}
    if req.get('item') is not None:
        if not _valid_text(req['item'], QUESTION_ITEM_BYTES):
            return None
        out['item'] = req['item']
    return out


def _inbox_requests(terminal, waiting, kind):
    """Return `(requests_state, sanitized_requests)` for one row. Empty when not blocked or not `current`."""
    raw_state = terminal.get('requests_state')
    req_state = raw_state if raw_state in REQUEST_STATES else 'unknown'
    if not waiting or req_state != 'current' or not isinstance(terminal.get('requests'), list):
        return req_state, []
    return req_state, [clean for req in terminal['requests'] if (clean := _sanitize_request(req, kind)) is not None]


def _pending_permission_tool(requests):
    """Return `(tool, is_hook)` from sanitized inbox requests, else `(None, False)`. Never returns `arg`."""
    for req in requests:
        if req['kind'] == 'permission' and req['status'] == 'pending' and req.get('tool'):
            decisions = req['respond']['decisions']
            is_hook = (req['method'] == 'hook' and req.get('arg_truncated') is False
                       and 'accept' in decisions and 'decline' in decisions)
            return req['tool'], is_hook
    return None, False


def _host_info(pwa):
    pwa = pwa or store_lib.CHAT_PWA_DEFAULTS
    return {'name': pwa['name'], 'theme_color': pwa['theme_color'], 'icon_tint': pwa['icon_tint']}


def _inbox_row(terminal, allow_screen=True, remote_machine=None, allow_answer=True, coordinator=None):
    """Build one derived inbox row dict shared by `render_inbox` and `GET /chat/api/list`."""
    if remote_machine is not None:
        allow_screen = False
    raw_address = terminal.get('address')
    address = _safe_str(raw_address)
    address_ok = isinstance(raw_address, str) and PAGE_PATH.fullmatch(PAGE_PREFIX + raw_address) is not None
    raw_chat = terminal.get('chat')
    chat = raw_chat if raw_chat in ('record', 'guessed', 'none') else 'none'
    has_chat = chat in ('record', 'guessed') and address_ok
    can_screen = bool(allow_screen and remote_machine is None and address_ok)
    raw_state = terminal.get('state')
    state = raw_state if isinstance(raw_state, str) and raw_state in STATE_LABELS else None
    waiting = state == 'blocked'
    name = _safe_str(terminal.get('name')) or address
    raw_agent = terminal.get('agent')
    agent = _safe_str(raw_agent) if isinstance(raw_agent, str) and raw_agent else None
    agent_label = AGENT_LABELS.get(agent, agent) if agent else ''
    raw_role = terminal.get('role')
    role = raw_role if isinstance(raw_role, str) and ROLE_RE.fullmatch(raw_role) else None
    raw_title = _safe_str(terminal.get('title'))
    title = raw_title if raw_title.strip() else ''
    cwd = _short_cwd(_safe_str(terminal.get('cwd')))
    detail = title or cwd or (address if name != address else '')
    raw_kind = terminal.get('kind')
    kind = raw_kind if (waiting and isinstance(raw_kind, str) and raw_kind in push_front.BLOCKED_KINDS) else None
    requests_state, requests = _inbox_requests(terminal, waiting, kind)
    terminal_badge = TERMINAL_KIND_BADGES.get(kind) if kind else None
    if terminal_badge and kind == 'permission':
        tool, is_hook = _pending_permission_tool(requests)
        if tool:
            base = 'Needs permission' if (is_hook and allow_answer) else terminal_badge
            terminal_badge = f'{base} · {tool}'
    if remote_machine is not None:
        badge = (terminal_badge or 'Waiting for your answer') if waiting else None
    elif terminal_badge and (has_chat or can_screen):
        badge = terminal_badge
    elif waiting and has_chat:
        badge = 'Waiting for your answer'
    elif waiting and can_screen:
        badge = 'Waiting in terminal'
    else:
        badge = None
    return {
        'address': address,
        'name': name,
        'machine': remote_machine,
        'space': _space_name(terminal),
        'role': role,
        'coordinator': coordinator,
        'linked': coordinator is not None,
        'agent': agent,
        'agent_label': agent_label,
        'state': state,
        'state_pills': _state_pills(state or '', has_chat),
        'kind': kind,
        'chat': chat,
        'has_chat': has_chat,
        'can_send': terminal.get('can_send') is True,
        'can_screen': can_screen,
        'detail': detail,
        'badge': badge,
        'requests_state': requests_state,
        'requests': requests,
    }


def _row_links(row):
    """The links and the question slot of one `_inbox_row` dict, as plain text: `_pane_row_html` draws them, and
    `chat_row` gives them to `GET /api/v1/chat/terminals`, so the page and the read show the same row. `name_href`: the
    thread page, else the screen page, else None. `screen_href`: the Screen link of a row with no chat, or None. `slot`:
    the question slot, or None: `peek` (the page peeks the question over the socket), `badge` and `link` (`href`,
    `words`) or None."""
    address, has_chat, can_screen = row['address'], row['has_chat'], row['can_screen']
    thread = {'href': PAGE_PREFIX + address, 'words': 'Open thread'} if has_chat else None
    screen = {'href': SCREEN_PAGE_PREFIX + address, 'words': 'Open screen'} if can_screen else None
    link = thread or screen
    slot = None
    if row['badge'] is not None:
        peek = row['kind'] not in ('permission', 'auth') and has_chat
        slot = {'peek': peek, 'badge': row['badge'], 'link': link}
    return {
        'name_href': link['href'] if link else None,
        'screen_href': screen['href'] if (screen and not has_chat) else None,
        'slot': slot,
    }


def _pane_row_html(row):
    """Render one derived inbox row dict (from `_inbox_row`) as HTML, with the links of `_row_links`."""
    links = _row_links(row)
    address, remote_machine = row['address'], row['machine']
    waiting = row['state'] == 'blocked'
    name_html, addr_html = html.escape(row['name']), html.escape(address)
    row_cls = ('pane-row is-waiting' if waiting else 'pane-row') + (' is-linked' if row['linked'] else '')
    host_pill = f'<span class="host-pill">{html.escape(remote_machine)}</span>' if remote_machine else ''
    if links['name_href']:
        name_el = f'<a class="pane-name pane-link" href="{html.escape(links["name_href"])}">{name_html}</a>'
    else:
        name_el = f'<span class="pane-name">{name_html}</span>'
    pills = ''.join(f'<span class="state-pill {p["tone"]}">{p["label"]}</span>' for p in row['state_pills'])
    screen_link = (f'<a class="pane-screen-link" href="{html.escape(links["screen_href"])}">Screen</a>'
                   if links['screen_href'] else '')
    top = f'<div class="pane-top"><div class="pane-head">{name_el}{host_pill}{pills}</div>{screen_link}</div>'
    meta_bits = [bit for bit in (row['agent_label'], row['detail']) if bit]
    sub = f'<p class="pane-msg">{html.escape(" · ".join(meta_bits))}</p>' if meta_bits else ''
    slot = links['slot']
    q_slot = ''
    if slot is not None:
        link = slot['link']
        link_html = (f'<a class="q-thread-link" href="{html.escape(link["href"])}">{link["words"]} '
                     '<svg class="i" aria-hidden="true"><use href="#chev"/></svg></a>') if link else ''
        peek_attrs = (f' data-q-slot="{addr_html}" data-thread-href="{html.escape(link["href"])}"'
                      if slot['peek'] else '')
        q_slot = (f'<div class="inbox-q-slot"{peek_attrs}><div class="inbox-q-fallback">'
                  f'<span class="inbox-q-badge">{html.escape(slot["badge"])}</span>{link_html}</div></div>')
    machine_attr = f' data-machine="{html.escape(remote_machine)}"' if remote_machine else ''
    return (f'<article class="{row_cls}" data-address="{addr_html}" data-state="{row["state"] or "none"}" '
            f'data-chat="{row["chat"]}"{machine_attr}>{top}{sub}{q_slot}</article>')


def _updated_at(terminal):
    """The bridge field `updated_at` (milliseconds), or None without a valid time, as from an older bridge."""
    value = terminal.get('updated_at')
    return value if type(value) is int and 0 < value <= UPDATED_AT_MAX else None


def chat_row(row, updated_at=None):
    """One row of `GET /api/v1/chat/terminals` (ChatRow of packages/servr/api/openapi.json), drawn from one
    `_inbox_row` dict with the links of `_row_links`: the facts of the row that `_pane_row_html` draws on the page."""
    links = _row_links(row)
    return {
        'address': row['address'], 'name': row['name'],
        'message': ' · '.join(bit for bit in (row['agent_label'], row['detail']) if bit),
        'state': row['state'] or 'none', 'chat': row['chat'], 'waiting': row['state'] == 'blocked',
        'linked': row['linked'], 'machine': row['machine'], 'nameHref': links['name_href'],
        'screenHref': links['screen_href'], 'pills': [dict(pill) for pill in row['state_pills']], 'slot': links['slot'],
        'updatedAt': updated_at,
    }


def _other_host_card(pwa):
    url = pwa.get('other_host_url')
    if not url:
        return ''
    name = pwa.get('other_host_name') or 'Other host'
    e = html.escape
    return (
        f'<a class="host-link" href="{e(url)}" target="_blank" rel="noopener noreferrer">'
        '<span class="other-host-mark" aria-hidden="true"><svg><use href="#sprig"/></svg></span>'
        '<span class="host-link-text">'
        f'<b>Panes on {e(name)}</b>'
        f'<small>Opens {e(name)} in its own window</small>'
        '</span>'
        '<svg class="i ext-ico" aria-hidden="true"><use href="#ext"/></svg>'
        '</a>'
    )


def list_failure(reason=''):
    """The line of the list page in place of the list. `reason` is HTML."""
    return f'<p id="failure" class="inbox-notice">The Herdr chat bridge gave no list of the terminals{reason}. Load the page again.</p>'


def _parse_list_result(raw, code):
    """Parse stdout and exit code of `herdr-chat-bridge list` into `(kind, payload, api_error)`."""
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        data = None
    data = data if isinstance(data, dict) else {}
    terminals = data.get('terminals')
    if (code != 0 or data.get('v') != 1 or not isinstance(terminals, list)
            or not all(isinstance(terminal, dict) for terminal in terminals)):
        known = data.get('type') == 'error' and data.get('code') in LIST_CODES
        err_code = data['code'] if known else 'list_failed'
        status = 504 if err_code == 'hc_timeout' else 502
        msg = (f'The chat bridge gave no terminal list ({err_code}).' if known
               else 'The chat bridge gave no valid terminal list.')
        return 'err', list_failure(f' (<code>{err_code}</code>)' if known else ''), (status, err_code, msg)
    return 'ok', terminals, None


def parse_terminal_list(raw, code):
    """Parse stdout and exit code of `herdr-chat-bridge list` into `('ok', terminals)` or `('err', html)`."""
    return _parse_list_result(raw, code)[:2]


def inbox_layout(terminals):
    """The order of the inbox page for a parsed bridge list: `(groups, links, machines)`. `groups` is the list of
    `(space, entries)` of the local rows, `machines` the list of `(machine, entries)` of the checked remote coordinators,
    each entry `(list index, terminal)`, top first; `links` maps the index of a task row to the index of its coordinator.
    render_inbox draws this order with page_blocks, and the open queue (queue_front.py) uses it to order panes with the
    same time."""
    local = [(idx, t) for idx, t in enumerate(terminals) if is_local_terminal(t)]
    remote = [(idx, t) for idx, t in enumerate(terminals) if is_remote_coordinator(t)]

    # v1 ordering (it does not use `updated_at` of the bridge `list`): inside a group, order by state
    # (blocked, working, idle, then the rest) keeping bridge list order; groups with a waiting pane first,
    # then the rest in list order of their first pane. The local group without a space ("Other", mostly plain
    # shells) is always the last local group, also with a waiting pane; the page draws it below the machines
    # (page_blocks).
    def pane_key(entry):
        idx, term = entry
        state = term.get('state') if isinstance(term.get('state'), str) else ''
        return (STATE_RANK.get(state, 3), idx)

    def group_key(item):
        _, entries = item
        waiting = any(t.get('state') == 'blocked' for _, t in entries)
        return (0 if waiting else 1, min(idx for idx, _ in entries))

    # A local task row shows directly below its coordinator, in the space of the coordinator. A cluster is one
    # row and its task rows; it sorts by its most urgent state, then by the list order of its first row.
    def cluster_key(cluster):
        return (min(pane_key(entry)[0] for entry in cluster), min(idx for idx, _ in cluster))

    links = _coordinator_links(local)
    tasks = {}
    for idx, term in local:
        if idx in links:
            tasks.setdefault(links[idx], []).append((idx, term))
    clusters = {}
    for idx, term in local:
        if idx not in links:
            clusters.setdefault(_space_name(term), []).append(
                [(idx, term)] + sorted(tasks.get(idx, ()), key=pane_key))
    groups = {space: [entry for cluster in sorted(entries, key=cluster_key) for entry in cluster]
              for space, entries in clusters.items()}
    machines = {}
    for idx, term in remote:
        machines.setdefault(term['machine'], []).append((idx, term))
    return (sorted(groups.items(), key=lambda item: (item[0] is None, group_key(item))), links,
            [(machine, sorted(entries, key=pane_key)) for machine, entries in sorted(machines.items(), key=group_key)])


def page_blocks(groups, machines, space):
    """The blocks of the inbox page, top first: each local group with a space, each machine, then the local group
    without a space ("Other", mostly plain shells), also when it waits. `space(group)` is the space of a local group,
    None for "Other". The app page (inbox.ts, blocks) draws the same order."""
    named = [group for group in groups if space(group) is not None]
    return named + list(machines) + [group for group in groups if space(group) is None]


def inbox_terminals(terminals):
    """The terminals of the inbox page in the order of the page, top first."""
    groups, _, machines = inbox_layout(terminals)
    return [term for _, entries in page_blocks(groups, machines, lambda group: group[0]) for _, term in entries]


def inbox_model(terminals, pwa=None, allow_screen=True, allow_question_answer=True):
    """Derive the shared inbox data model (used by HTML `render_inbox` and SV1 `GET /chat/api/list`)."""
    groups, links, machines = inbox_layout(terminals)
    by_idx = {idx: term for _, entries in groups for idx, term in entries}
    local_groups = []
    for space, entries in groups:
        rows = [
            _inbox_row(
                t,
                allow_screen=allow_screen,
                allow_answer=allow_question_answer,
                coordinator=_safe_str(by_idx[links[idx]].get('address')) if idx in links else None,
            )
            for idx, t in entries
        ]
        local_groups.append({
            'space': space,
            'label': space or 'Other',
            'waiting': sum(1 for row in rows if row['state'] == 'blocked'),
            'count': len(rows),
            'rows': rows,
        })
    machine_groups = []
    for machine, entries in machines:
        rows = [
            _inbox_row(t, allow_screen=False, remote_machine=machine, allow_answer=allow_question_answer)
            for _, t in entries
        ]
        machine_groups.append({
            'machine': machine,
            'waiting': sum(1 for row in rows if row['state'] == 'blocked'),
            'count': len(rows),
            'rows': rows,
        })
    return {'v': API_VERSION, 'host': _host_info(pwa), 'groups': local_groups, 'machines': machine_groups}


def hello_payload(pwa=None, rail_enabled=False):
    """Derive the SV2 `GET /chat/api/hello` JSON object."""
    features = ['list', 'queue', 'respond_answers', 'screen', 'thread_ws']
    if rail_enabled:
        features.append('owner_rail')
        features.sort()
    return {
        'v': API_VERSION,
        'host': _host_info(pwa),
        'bridge_installed': installed(),
        'limits': {
            'chat_sockets': SOCKETS,
            'command_bytes': FRAME_BYTES,
            'line_bytes': LINE_BYTES,
            'request_bytes': REQUEST_BYTES_MAX,
        },
        'features': features,
    }


def _machine_block_html(group):
    """The block of the checked coordinators of another machine on the inbox page."""
    waiting, count, machine = group['waiting'], group['count'], group['machine']
    meta_parts = ([f'{waiting} waiting'] if waiting else []) + [f'{count} coordinator' + ('' if count == 1 else 's')]
    machine_html = html.escape(machine)
    return (
        f'<section class="space-block remote-machine-block" data-machine="{machine_html}" '
        f'aria-label="Machine {machine_html}">'
        '<div class="space-head">'
        '<svg class="i" aria-hidden="true"><use href="#term"/></svg>'
        f'<span>{machine_html}</span>'
        f'<span class="space-meta">{" &middot; ".join(meta_parts)}</span>'
        '</div>'
        '<div class="pane-list">'
        + ''.join(_pane_row_html(row) for row in group['rows'])
        + '</div></section>'
    )


def render_inbox(result, pwa=None, rail_enabled=False, allow_screen=True, allow_question_answer=True,
                 allow_push=True, rail_host=None, queue_enabled=False, snapshot=None):
    """Render the phone-first inbox page from `parse_terminal_list` output and host PWA config. `rail_host` is the label
    of the producer host for each owner row (data-rail-host, set as text by chat-rail.js), or None. `queue_enabled`:
    the page follows the open queue (/chat/queue) and moves to the oldest open item. `snapshot`: optional
    `last_result.Snapshot` supplying the age of the list and any background refresh failure."""
    pwa = pwa or store_lib.CHAT_PWA_DEFAULTS
    kind, payload = result
    host_name = html.escape(pwa['name'])
    rail_flag = 'true' if rail_enabled else 'false'
    answer_flag = 'true' if allow_question_answer else 'false'
    queue_flag = 'true' if queue_enabled else 'false'
    rail_host_attr = f' data-rail-host="{html.escape(rail_host)}"' if rail_host else ''
    parts = [
        f'<div id="chat" class="chat chat-inbox-view" data-host-name="{host_name}" data-rail-enabled="{rail_flag}" '
        f'data-allow-question-answer="{answer_flag}" data-queue="{queue_flag}">',
        ICONS,
        '<header class="head app-head">',
        '<span class="host-mark" aria-hidden="true"><svg><use href="#sprig"/></svg></span>',
        f'<h2 class="host-title">{host_name}</h2>',
        '<span class="live-dot" title="Local host" aria-hidden="true"></span>',
        '<span class="gap"></span>',
        '<button id="inbox-refresh" class="icon-btn" type="button" aria-label="Refresh pane list" title="Refresh">'
        '<svg class="i" aria-hidden="true"><use href="#again"/></svg></button>',
        _theme_controls(include_push=allow_push),
        '</header>',
        # The push state line (chat-inbox.js): shown only when push cannot work for this phone.
        '<p id="push-line" class="push-line" role="status" hidden></p>' if allow_push else '',
        '<div class="screen-body"><div class="col inbox-pad">',
        (
            f'<section id="owner-rail-slot" class="owner-rail-slot" data-rail-ws="/chat/rail/ws" '
            f'data-rail-enabled="true"{rail_host_attr} aria-label="Owner decisions">'
            '<div class="owner-rail-status" role="status"><span class="owner-rail-label">Owner tasks: none</span></div>'
            '</section>'
            if rail_enabled else
            '<section id="owner-rail-slot" class="owner-rail-slot" data-rail-ws="/chat/rail/ws" '
            'data-rail-enabled="false" aria-label="Owner decisions" hidden></section>'
        ),
    ]
    if snapshot is not None and kind != 'missing':
        age_sec = max(0, int(snapshot.age))
        age_text = last_result.format_age(snapshot.age)
        utc = last_result.utc_text(snapshot.wall_time)
        lead = 'List updated' if kind == 'ok' else 'List check failed'
        status = f'{lead} {age_text} ({utc})'
        if snapshot.refreshing:
            status += ' · refreshing'
        parts.append(
            f'<p id="inbox-age" class="inbox-age" data-age-seconds="{age_sec}" '
            f'data-fetched-at="{html.escape(utc)}">{html.escape(status)}</p>'
        )
        if kind == 'ok' and snapshot.error:
            parts.append(
                f'<p id="inbox-refresh-error" class="inbox-notice inbox-refresh-error" role="status">'
                f'Refresh failed; showing the last list ({html.escape(age_text)}). Load the page again.</p>'
            )
    if kind == 'missing':
        parts.append(f'<div class="inbox-notice">{payload}</div>')
    elif kind == 'err':
        parts.append(payload)
    else:
        model = inbox_model(payload, pwa=pwa, allow_screen=allow_screen, allow_question_answer=allow_question_answer)
        if not model['groups'] and not model['machines']:
            parts.append('<p class="inbox-empty">No terminal of the Herdr app runs an agent on this host.</p>')
        else:
            for group in page_blocks(model['groups'], model['machines'], lambda group: group['space']):
                if 'machine' in group:
                    parts.append(_machine_block_html(group))
                    continue
                waiting, count, label = group['waiting'], group['count'], group['label']
                meta_parts = ([f'{waiting} waiting'] if waiting else []) + [f'{count} pane' + ('' if count == 1 else 's')]
                # data-space names the space ('' for Other): chat-inbox.js puts a fresh row only in its own space.
                parts.append(
                    f'<section class="space-block" data-space="{html.escape(group["space"] or "")}" '
                    f'aria-label="Space {html.escape(label)}">'
                    '<div class="space-head">'
                    '<svg class="i" aria-hidden="true"><use href="#folder"/></svg>'
                    f'<span>{html.escape(label)}</span>'
                    f'<span class="space-meta">{" &middot; ".join(meta_parts)}</span>'
                    '</div>'
                    '<div class="pane-list">'
                    + ''.join(_pane_row_html(row) for row in group['rows'])
                    + '</div></section>'
                )
    other = _other_host_card(pwa)
    if other:
        parts.append(other)
    parts.append('</div></div></div>')
    return '\n'.join(parts)


FAILURE_CODE = re.compile(r'\(<code>([a-z_]+)</code>\)')


def inbox_data(result, pwa=None, rail_enabled=False, allow_screen=True, allow_question_answer=True, allow_push=True,
               rail_host=None, queue_enabled=False, snapshot=None):
    """The inbox of render_inbox as data, for the JSON read GET /api/v1/chat/terminals (ChatTerminals of
    packages/servr/api/openapi.json): the same groups and rows (inbox_model, each row as chat_row), the age of the last
    result and the state of the list, and the flags of the page. The text of a failure is the line of the page with
    no markup."""
    pwa = pwa or store_lib.CHAT_PWA_DEFAULTS
    kind, payload = result
    state = {'ok': 'ok', 'err': 'failed'}.get(kind, 'missing')
    failure = code = None
    if state == 'failed':
        found = FAILURE_CODE.search(payload) if isinstance(payload, str) else None
        code = found.group(1) if found else None
        failure = html.unescape(re.sub(r'<[^>]+>', '', payload)) if isinstance(payload, str) else ''
    age = None
    if snapshot is not None and state != 'missing':
        age = {'seconds': max(0, int(snapshot.age)), 'text': last_result.format_age(snapshot.age),
               'at': last_result.utc_text(snapshot.wall_time), 'refreshing': bool(snapshot.refreshing)}
    groups, machines = [], []
    if state == 'ok':
        model = inbox_model(payload, pwa=pwa, allow_screen=allow_screen, allow_question_answer=allow_question_answer)
        # Not in the rows of inbox_model: GET /chat/api/list gives them too, and its contract has no such field.
        times = {_safe_str(terminal.get('address')): _updated_at(terminal) for terminal in payload}
        groups = [{'space': group['space'], 'rows': [chat_row(row, times.get(row['address'])) for row in group['rows']]}
                  for group in model['groups']]
        machines = [{'machine': group['machine'], 'rows': [chat_row(row, times.get(row['address'])) for row in group['rows']]}
                    for group in model['machines']]
    other = None
    if pwa.get('other_host_url'):
        other = {'name': pwa.get('other_host_name') or 'Other host', 'url': pwa['other_host_url']}
    return {
        'host': {'name': pwa['name'], 'otherHost': other},
        'flags': {'railEnabled': bool(rail_enabled), 'railHost': (rail_host or None) if rail_enabled else None,
                  'allowScreen': bool(allow_screen), 'allowQuestionAnswer': bool(allow_question_answer),
                  'allowPush': bool(allow_push), 'queueEnabled': bool(queue_enabled)},
        'list': {'state': state, 'code': code, 'failure': failure, 'age': age,
                 'refreshFailed': bool(state == 'ok' and snapshot is not None and snapshot.error)},
        'groups': groups,
        'machines': machines,
    }


_LIST_FALLBACK = object()
_LIST_FAILED = (502, 'list_failed', 'The chat bridge gave no terminal list.')
_BRIDGE_MISSING = (503, 'bridge_missing', 'The Herdr chat bridge is not installed.')
_SERVER_STOP = (503, 'server_stop', 'servr is stopping.')
_LIST_BUSY = (503, 'busy', 'The chat bridge list is busy.')


class Terminals:
    """The list page of one server run. Answers from the last result and refreshes it in the background after
    KEEP_SECONDS, with one child at a time and no lock held during the run."""

    def __init__(self, log, *, ttl=KEEP_SECONDS, runner=None, monotonic=time.monotonic, wall=time.time):
        self.log = log
        self.change = threading.Condition()
        self.stopped = False
        self._runner = runner
        self._cache = last_result.LastResult(
            self._run_once,
            ttl,
            wait_timeout=LIST_SECONDS + 2 * KILL_SECONDS,
            fallback_error=_LIST_FALLBACK,
            log=log,
            name='chat: list',
            monotonic=monotonic,
            wall=wall,
        )

    def _run_once(self):
        try:
            if self._runner is not None:
                raw = self._runner()
                kind, payload = raw[0], raw[1]
                api_error = raw[2] if len(raw) > 2 else None
            else:
                path = program()
                if path is None:
                    return False, None, ('missing', MISSING.format(hidden=''), _BRIDGE_MISSING)
                kind, payload, api_error = self.run(path)
        except Exception as error:  # the text of an error can hold a line
            self.log(f'chat: list: {type(error).__name__}')
            return False, None, ('err', list_failure(), _LIST_FAILED)
        if kind == 'ok':
            return True, payload, None
        if kind == 'missing':
            return False, None, ('missing', payload, api_error or _BRIDGE_MISSING)
        return False, None, ('err', payload, api_error or _LIST_FAILED)

    def _snapshot_with_error(self):
        """Return `(result, snapshot)` where `result` is `('missing'|'err'|'ok', payload, api_error)` and `snapshot` is
        a `last_result.Snapshot` or None when the bridge program is missing."""
        if self._runner is None and program() is None:
            return ('missing', MISSING.format(hidden=''), _BRIDGE_MISSING), None
        snap = self._cache.read()
        if snap.has_value:
            return ('ok', snap.value, None), snap
        err = snap.error
        if err is _LIST_FALLBACK:
            api_error = _SERVER_STOP if self.stopped else _LIST_BUSY
            return ('err', list_failure(), api_error), snap
        if isinstance(err, tuple) and len(err) == 3 and err[0] == 'missing':
            return err, None
        if isinstance(err, tuple) and len(err) == 3 and err[0] == 'err':
            return ('err', err[1] or list_failure(), _SERVER_STOP if self.stopped else (err[2] or _LIST_FAILED)), snap
        return ('err', list_failure(), _SERVER_STOP if self.stopped else _LIST_FAILED), snap

    def snapshot(self):
        """Return `(result, snapshot)`: `result` is `('missing'|'err'|'ok', payload)` and `snapshot` is a
        `last_result.Snapshot` or None when the bridge program is missing."""
        result, snap = self._snapshot_with_error()
        return result[:2], snap

    def fetch_with_error(self):
        """Return `('missing'|'err'|'ok', payload, api_error)` where `api_error` is `(status, code, message)` or None."""
        return self._snapshot_with_error()[0]

    def fetch(self):
        """Return `('missing', html)`, `('err', html)` or `('ok', terminals)`."""
        return self.snapshot()[0]

    def data(self, **flags):
        """The inbox of the current list as data (inbox_data), with the flags of body()."""
        result, snap = self.snapshot()
        return inbox_data(result, snapshot=snap, **flags)

    def list_json(self, pwa=None):
        """Return `(http_status, json_dict)` for SV1 `GET /chat/api/list` using the shared `Terminals` cache."""
        (kind, payload, api_error), snap = self._snapshot_with_error()
        if kind != 'ok':
            status, code, message = api_error or _LIST_FAILED
            return status, {'error': {'code': code, 'message': message}}
        model = inbox_model(payload, pwa=pwa, allow_screen=True, allow_question_answer=True)
        return 200, {
            **model,
            'fetched_at': last_result.utc_iso(snap.wall_time),
            'age_seconds': max(0, int(snap.age)),
            'refreshing': bool(snap.refreshing),
            'refresh_failed': bool(snap.error),
        }

    def remote_coordinator(self, address):
        """Return the terminal dict when `address` is a checked remote coordinator in the current list, else None."""
        if remote_address_machine(address) is None:
            return None
        kind, payload = self.fetch()
        if kind != 'ok':
            return None
        for terminal in payload:
            if is_remote_coordinator(terminal) and terminal.get('address') == address:
                return terminal
        return None

    def body(self, pwa=None, rail_enabled=False, allow_screen=True, allow_question_answer=True, allow_push=True,
             rail_host=None, queue_enabled=False):
        """The rendered inbox HTML body for the current list and host PWA settings."""
        result, snap = self.snapshot()
        return render_inbox(
            result,
            pwa=pwa,
            rail_enabled=rail_enabled,
            rail_host=rail_host,
            allow_screen=allow_screen,
            allow_question_answer=allow_question_answer,
            allow_push=allow_push,
            queue_enabled=queue_enabled,
            snapshot=snap,
        )

    def run(self, path):
        """Run one `list` child. Killed at LIST_SECONDS, above LINE_BYTES and at the stop of the server."""
        with self.change:
            if self.stopped:
                return 'err', list_failure(), (503, 'server_stop', 'servr is stopping.')
            child = subprocess.Popen([path, 'list'], env=child_env(), bufsize=0, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            errors = Stderr(child)
        output, data, end = child.stdout, bytearray(), time.monotonic() + LIST_SECONDS
        try:
            while len(data) <= LINE_BYTES and not self.stopped:
                wait = min(end - time.monotonic(), TURN_SECONDS)
                if wait <= 0:
                    return ('err', list_failure(f' within {LIST_SECONDS} seconds'),
                            (504, 'hc_timeout', f'The terminal list did not finish within {LIST_SECONDS} seconds.'))
                exited = child.poll() is not None
                if output.closed and exited:
                    return _parse_list_result(data, child.returncode)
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
            if self.stopped:
                return 'err', list_failure(), (503, 'server_stop', 'servr is stopping.')
            return 'err', list_failure(), (502, 'too_large', 'The terminal list exceeded the bridge limit.')
        finally:
            if child.poll() is None:
                errors.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    child.wait(KILL_SECONDS)
            output.close()
            errors.failed(self.log, 'list', child.returncode)

    def stop(self):
        """The server stops: no child starts any more, and the running one is killed."""
        with self.change:
            self.stopped = True
            self.change.notify_all()
        self._cache.stop(wait=LIST_SECONDS)


# ---------------------------------------------------------------------------
# Read-only screen fallback (`herdr-chat-bridge screen <address>` only)
# ---------------------------------------------------------------------------
def _screen_error(status, code, message):
    return status, {'error': {'code': code, 'message': message}}


def parse_screen(address, raw, code):
    """Parse stdout and exit code of `herdr-chat-bridge screen <address>` into `(http_status, json_dict)`."""
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        data = None
    data = data if isinstance(data, dict) else {}
    if code == 0 and data.get('v') == 1 and isinstance(data.get('text'), str):
        return 200, {'v': 1, 'address': address, 'text': data['text'], 'cut': bool(data.get('cut', False))}
    err_code = data.get('code') if data.get('type') == 'error' and data.get('code') in SCREEN_CODES else None
    if err_code == 'other_machine':
        return _screen_error(403, err_code, 'The terminal is on another host.')
    if err_code == 'no_terminal':
        return _screen_error(404, err_code, 'No such terminal runs on this host.')
    if err_code == 'hc_timeout':
        return _screen_error(504, err_code, 'The terminal did not answer in time.')
    if err_code == 'too_large':
        return _screen_error(502, err_code, 'The terminal screen output exceeded the bridge limit.')
    if err_code:
        return _screen_error(502, err_code, f'The chat bridge gave no screen snapshot ({err_code}).')
    return _screen_error(502, 'screen_failed', 'The chat bridge gave no valid screen snapshot.')


class Screens:
    """Bounded runner for `herdr-chat-bridge screen <address>`. Never runs any other subcommand and sends no stdin."""

    def __init__(self, log):
        self.log = log
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(SCREEN_SLOTS)
        self.stopped = False
        self.children = set()

    def snapshot(self, address):
        """Return `(http_status, json_dict)` for `screen <address>`."""
        if '/' in address:
            return _screen_error(403, 'other_machine', 'The terminal is on another host.')
        path = program()
        if path is None:
            return _screen_error(503, 'bridge_missing', 'The Herdr chat bridge is not installed.')
        if not self.slots.acquire(blocking=False):
            return _screen_error(503, 'busy', 'Too many screen snapshots are running now.')
        try:
            return self._run(path, address)
        except Exception as error:  # never log screen contents
            self.log(f'chat: screen: {address}: {type(error).__name__}')
            return _screen_error(502, 'screen_failed', 'The chat bridge gave no screen snapshot.')
        finally:
            self.slots.release()

    def _run(self, path, address):
        with self.lock:
            if self.stopped:
                return _screen_error(503, 'server_stop', 'servr is stopping.')
            child = subprocess.Popen([path, 'screen', address], env=child_env(), bufsize=0,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     start_new_session=True)
            errors = Stderr(child)
            self.children.add(errors)
        output, data, end = child.stdout, bytearray(), time.monotonic() + SCREEN_SECONDS
        try:
            while len(data) <= SCREEN_BYTES and not self.stopped:
                wait = min(end - time.monotonic(), TURN_SECONDS)
                if wait <= 0:
                    return _screen_error(504, 'hc_timeout', f'The screen snapshot did not finish within {SCREEN_SECONDS} seconds.')
                exited = child.poll() is not None
                if output.closed and exited:
                    return parse_screen(address, data, child.returncode)
                if output.closed:
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        child.wait(wait)
                elif select.select([output], [], [], wait)[0]:
                    chunk = os.read(output.fileno(), READ_BYTES)
                    data += chunk
                    if not chunk:
                        output.close()
                elif exited:
                    output.close()
            if self.stopped:
                return _screen_error(503, 'server_stop', 'servr is stopping.')
            return _screen_error(502, 'too_large', 'The screen snapshot exceeded the size limit.')
        finally:
            if child.poll() is None:
                errors.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    child.wait(KILL_SECONDS)
            output.close()
            errors.failed(self.log, f'screen {address}', child.returncode)
            with self.lock:
                self.children.discard(errors)

    def stop(self):
        with self.lock:
            self.stopped = True
            running = list(self.children)
        for errors in running:
            if errors.child.poll() is None:
                errors.kill()


# ---------------------------------------------------------------------------
# WebSocket bridge session
# ---------------------------------------------------------------------------
def _is_safe_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and -SAFE_INT_MAX <= value <= SAFE_INT_MAX


def _valid_text(value, max_bytes):
    if not isinstance(value, str) or value == '' or '\x00' in value:
        return False
    try:
        return len(value.encode('utf-8')) <= max_bytes
    except UnicodeEncodeError:
        return False


def _valid_question_answer(data, raw_bytes):
    """Validate `question.answer` shape and size before forwarding to the bridge (the bridge checks again)."""
    if raw_bytes > QUESTION_ANSWER_BYTES:
        return False
    if set(data.keys()) != QUESTION_TOP_KEYS:
        return False
    cmd_id = data.get('id')
    if not (_valid_text(cmd_id, QUESTION_ID_BYTES) or _is_safe_int(cmd_id)):
        return False
    if not _valid_text(data.get('item'), QUESTION_ITEM_BYTES):
        return False
    answers = data.get('answers')
    if not isinstance(answers, list) or not (1 <= len(answers) <= QUESTION_MAX_QUESTIONS):
        return False
    seen_indices = set()
    for entry in answers:
        if not isinstance(entry, dict):
            return False
        keys = set(entry.keys())
        if not keys.issubset(QUESTION_ANSWER_KEYS) or 'question_index' not in keys or 'selected' not in keys:
            return False
        if entry.get('custom_text') is not None:
            return False
        idx = entry.get('question_index')
        if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < QUESTION_MAX_QUESTIONS):
            return False
        if idx in seen_indices:
            return False
        seen_indices.add(idx)
        selected = entry.get('selected')
        if not isinstance(selected, list) or not (1 <= len(selected) <= QUESTION_MAX_OPTIONS):
            return False
        seen_labels = set()
        for label in selected:
            if not _valid_text(label, QUESTION_LABEL_BYTES) or label in seen_labels:
                return False
            seen_labels.add(label)
    return True


def _pi_text(value, max_chars, bad):
    """A label or a typed answer: text of 1 to `max_chars` characters with no control character and no lone surrogate."""
    return (isinstance(value, str) and 0 < len(value) <= max_chars and _utf8_ok(value)
            and bad.search(value) is None)


def _valid_pi_answers(answers):
    """The shape of `answers` (contract B3): each question one time, labels with no repeat, a typed answer not blank."""
    if not isinstance(answers, list) or not 1 <= len(answers) <= PI_MAX_QUESTIONS:
        return False
    seen = set()
    for entry in answers:
        if (not isinstance(entry, dict) or not set(entry) <= QUESTION_ANSWER_KEYS
                or 'question_index' not in entry or 'selected' not in entry):
            return False
        index, selected, typed = entry['question_index'], entry['selected'], entry.get('custom_text')
        if type(index) is not int or not 0 <= index < PI_MAX_QUESTIONS or index in seen:
            return False
        seen.add(index)
        if (not isinstance(selected, list) or len(selected) > PI_MAX_LABELS
                or not all(_pi_text(label, PI_LABEL_CHARS, PI_BAD_LABEL_RE) for label in selected)
                or len(set(selected)) != len(selected)):
            return False
        # Blank as the bridge reads it (JavaScript trim), which also drops U+FEFF.
        if typed is not None and (not _pi_text(typed, PI_TEXT_CHARS, PI_BAD_TEXT_RE)
                                  or typed.replace('\ufeff', ' ').strip() == ''):
            return False
        if not selected and typed is None:
            return False
    return True


def _valid_request_respond(data, raw_bytes):
    """Validate `request.respond` shape and size before forwarding to the bridge (the bridge checks again). With
    `answers` (a question), the decision is `accept`."""
    if raw_bytes > REQUEST_BYTES_MAX or set(data.keys()) - {'answers'} != REQUEST_RESPOND_KEYS:
        return False
    version = data.get('v')
    if type(version) is not int or version != 1:
        return False
    cmd_id = data.get('id')
    if not (_valid_text(cmd_id, QUESTION_ID_BYTES) or _is_safe_int(cmd_id)):
        return False
    req_id = data.get('request_id')
    if not isinstance(req_id, str) or REQUEST_ID_RE.fullmatch(req_id) is None:
        return False
    session = data.get('session')
    if not _valid_text(session, QUESTION_ITEM_BYTES) or BAD_TOOL_RE.search(session):
        return False
    if 'answers' in data:
        return data.get('decision') == 'accept' and _valid_pi_answers(data['answers'])
    return data.get('decision') in REQUEST_DECISIONS


def _no_dup_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('Duplicate JSON key.')
        obj[key] = value
    return obj


def command(frame, allowed=COMMANDS):
    """True when a frame of the page is a command for the bridge: one JSON object with a type in `allowed` (and, for
    `question.answer` and `request.respond`, a valid shape and size). A frame with a raw line end is none: it would be
    more than one line of the bridge."""
    if b'\n' in frame or b'\r' in frame:
        return False

    def no_number(value):
        raise ValueError('A JSON number must be finite.')
    try:
        data = json.loads(frame.decode('utf-8'), parse_constant=no_number, object_pairs_hook=_no_dup_object)
    except (ValueError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    kind = data.get('type')
    if kind not in allowed:
        return False
    if kind == 'question.answer':
        return _valid_question_answer(data, len(frame))
    if kind == 'request.respond':
        return _valid_request_respond(data, len(frame))
    return True


def _safe_log_token(value):
    if LOG_ITEM.fullmatch(value):
        return value
    return 'sha256:' + hashlib.sha256(value.encode('utf-8', 'surrogatepass')).hexdigest()[:12]


def logged_command(frame):
    """Safe log label for a forwarded `question.answer` or `request.respond` command, else None. Never logs decisions."""
    data = json.loads(frame.decode('utf-8'))
    kind = data.get('type')
    if kind == 'question.answer':
        return f'question.answer item {_safe_log_token(data["item"])}'
    if kind == 'request.respond':
        return f'request.respond id {_safe_log_token(data["request_id"])}'
    return None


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


def serve(handler, address, chats, alive, commands=COMMANDS, route='local'):
    """Answer one admitted request with a WebSocket, until the page or the bridge leaves, the login session ends or the
    server stops. `alive()` is True while the login session of the handshake lives. `commands` names the frame types
    this socket may forward to the bridge, and `route` (`local`, `public` or `tailnet`) names its admission in the log.
    Returns None, or (status, code, message, headers) of the plain answer when
    no socket was opened."""
    try:
        accept = websocket.accept_value(handler)
    except websocket.Refused as refused:
        return refused.status, 'INVALID_REQUEST', refused.message, refused.headers
    session = Session(address, chats, alive, commands=commands, route=route)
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

    def __init__(self, address, chats, alive, commands=COMMANDS, route='local'):
        self.address, self.chats, self.alive, self.route = address, chats, alive, route
        self.commands = tuple(commands)
        self.ws = self.child = None
        # The bytes that wait for the bridge, and the bytes of the bridge that are no whole line yet.
        self.input, self.lines = bytearray(), bytearray()
        # Each logged command (`question.answer` or `request.respond`) in the input: [offset after line end, log label].
        self.answers = []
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
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          start_new_session=True)
            self.errors = Stderr(self.child)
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
            elif not command(payload, self.commands):
                self.say('servr.error', reason='not_a_command')
            elif self.child is not None and not self.child.stdin.closed:
                self.input += payload + b'\n'
                tag = logged_command(payload)
                if tag is not None:
                    self.answers.append([len(self.input), tag])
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
            self.answers.clear()
            self.end('session_end')
            return
        try:
            written = os.write(self.child.stdin.fileno(), self.input)
        except BlockingIOError:
            return
        except OSError:  # the bridge closed its input
            self.input.clear()
            self.answers.clear()
            return
        del self.input[:written]
        # One log line for each `question.answer` or `request.respond` whose last byte is now in the pipe of the bridge.
        for answer in self.answers:
            answer[0] -= written
            if answer[0] <= 0:
                self.chats.log(f'chat: {self.address}: {answer[1]} via {self.route}')
        self.answers = [answer for answer in self.answers if answer[0] > 0]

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
                    self.errors.kill()
                try:
                    code = child.wait(timeout=KILL_SECONDS)
                except subprocess.TimeoutExpired:
                    code = None
                child.stdout.close()
                self.chats.log(f'chat: {self.address}: the bridge stopped by {how}, pid {child.pid}, code {code}')
                self.errors.failed(self.chats.log, self.address, code)

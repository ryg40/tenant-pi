"""The phone routes of servr: Chatr pages and APIs, the PWA assets and service worker, Web Push,
the open queue and the owner-rail WebSocket proxy.

`servr_server.py` imports this module behind a `try`/`except ImportError` guard and calls `register(servr)`.
Without this module (the core edition), servr runs with no phone routes, no Chatr row on the root page, no
`pages.chat` in `/healthz`, and no tailnet serve listener. Python 3 standard library only.
"""
import html
import json
import re

import artifactr_store as store_lib
import chat_front
import push_front
import push_watcher
import queue_front
import rail_front

_servr = None

# The static files served only when the phone routes are present.
STATIC = {
    'chat.css': 'text/css; charset=utf-8',
    'chat.js': 'text/javascript; charset=utf-8',
    'chat-theme.js': 'text/javascript; charset=utf-8',
    'chat-cards.js': 'text/javascript; charset=utf-8',
    'chat-inbox.js': 'text/javascript; charset=utf-8',
    'chat-oldest.js': 'text/javascript; charset=utf-8',
    'chat-push.js': 'text/javascript; charset=utf-8',
    'chat-rail.js': 'text/javascript; charset=utf-8',
    'chat-rail-state.js': 'text/javascript; charset=utf-8',
    'chat-screen.js': 'text/javascript; charset=utf-8',
}

# The head of Chatr phone PWA pages: interactive-widget=resizes-content (no viewport-fit=cover so Android 3-button nav
# bars do not cover the bottom composer), host theme-color, manifest, icon, 4-theme + text-size bootstrapper before
# first paint, and host tint sheet.
CHAT_PAGE_HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, interactive-widget=resizes-content">
<meta name="text-scale" content="scale">
<meta name="theme-color" content="{theme_color}">
<title>{title}</title>
{pwa_links}<script src="/static/chat-theme.js"></script>
<link rel="stylesheet" href="/static/theme.css">
<link rel="stylesheet" href="/static/index.css">
{host_css}<link rel="stylesheet" href="/static/chat.css">
{scripts}</head>
"""
CHAT_PWA_LINKS = (
    '<link rel="manifest" href="/chat/manifest.webmanifest" crossorigin="use-credentials">\n'
    '<link rel="icon" href="/chat/icon.svg" type="image/svg+xml">\n'
)
CHAT_HOST_CSS_LINK = '<link rel="stylesheet" href="/chat/host.css">\n'

# The head of the Chatr app pages: the head of 200.html with the parts of CHAT_PAGE_HEAD for each host. The viewport
# with interactive-widget=resizes-content, the theme color, the title of the host, the Chatr theme controller
# chat-theme.js in place of theme.js (Chatr keeps its own themes and text sizes), and off the public origin the
# manifest, the icon and the host tint sheet. On the serve host the page draws no servr band (CHAT_BAND_META).
APP_VIEWPORT = re.compile(r'<meta name="viewport"[^>]*>')
APP_TITLE = re.compile(r'<title>[^<]*</title>')
APP_IMPORTS = ('chat-rail.js', 'chat-push.js')
APP_THEME_SCRIPT = '<script src="/static/theme.js"></script>'
CHAT_THEME_SCRIPT = '<script src="/static/chat-theme.js"></script>'
CHAT_BAND_META = '<meta name="servr-band" content="none">\n'

CHAT_ASSET_PATHS = frozenset((
    chat_front.MANIFEST_PATH,
    chat_front.HOST_CSS_PATH,
    chat_front.ICON_SVG_PATH,
    chat_front.ICON_192_PATH,
    chat_front.ICON_512_PATH,
    chat_front.SW_PATH,
    push_front.KEY_PATH,
    push_front.SUBSCRIBE_PATH,
    push_front.UNSUBSCRIBE_PATH,
    push_front.HELD_PATH,
))


def register(servr):
    """Bind this module to `servr_server` once at import time."""
    global _servr
    _servr = servr


def chat_policy():
    """The Chatr pages also allow same-origin icons, a service worker and a manifest (phone PWA)."""
    return _servr.PAGE_POLICY + "; img-src 'self'; worker-src 'self'; manifest-src 'self'"


def nav_link():
    return ('chat', chat_front.LIST_PATH, 'Commandr')


def root_row():
    return (f'<li><a href="{chat_front.LIST_PATH}">Commandr</a> '
            '<span>The agent terminals of the Herdr app, and the live chat of each one.</span></li>\n')


def add_healthz(data):
    if chat_front.installed():
        data['modules'].append('chat')
        data['pages']['chat'] = chat_front.LIST_PATH


def add_module_state(states):
    if chat_front.installed():
        states['chat'] = True


def is_non_page(path):
    """True for phone routes that are APIs, sockets or assets and get 401 instead of a login redirect."""
    return (path.startswith((chat_front.SOCKET_PREFIX, chat_front.SCREEN_PREFIX, chat_front.API_PREFIX))
            or path in (rail_front.SOCKET_PATH, queue_front.PATH)
            or path in CHAT_ASSET_PATHS)


def chat_pwa_config():
    """The Chatr PWA config dict read from config.json, falling back to safe defaults on absence or error."""
    data = _servr.read_config_object()
    if data is None:
        return dict(store_lib.CHAT_PWA_DEFAULTS)
    try:
        return store_lib.chat_pwa_of(data)
    except store_lib.ConfigError:
        return dict(store_lib.CHAT_PWA_DEFAULTS)


def chat_desktop_band():
    return (
        '<header class="band chat-desktop-band">\n'
        f'<a class="mark" href="/">{_servr.MARK_NAME}</a>\n'
        '<h1 class="page-name">Commandr</h1>\n'
        + _servr.section_links('chat') + '\n'
        f'<span class="band-end">{_servr.LOGOUT}</span>\n'
        '</header>\n'
    )


def chat_pwa_page(handler, title, body, pwa, scripts='', main='chat'):
    """Render a Chatr page with CHAT_PAGE_HEAD and chat_policy(). Omits the desktop servr band on the serve host and
    omits PWA asset links on publicOrigin (where PWA routes are closed)."""
    e = html.escape
    band = '' if handler.tailnet else chat_desktop_band()
    with_pwa = not _servr.public_of(handler)
    doc = (CHAT_PAGE_HEAD.format(
        title=e(title),
        theme_color=e(pwa['theme_color']),
        pwa_links=CHAT_PWA_LINKS if with_pwa else '',
        host_css=CHAT_HOST_CSS_LINK if with_pwa else '',
        scripts=_servr.page_scripts(handler, scripts),
    ) + f'<body>\n{_servr.SKIP_LINK}\n{band}<main class="{main}" id="main" tabindex="-1">\n'
        f'{body}\n</main>\n</body>\n</html>\n')
    return _servr.page(doc, 200, chat_policy())


def chat_app_head(page_bytes, pwa, with_pwa, band):
    """The page of a Chatr app section: 200.html with the head of each host (see APP_VIEWPORT). The body and its inline
    script stay as they are, so the hash of the policy holds. Raises ValueError when the page has no single head, no
    viewport, no title or no theme.js script: the caller then draws the classic page."""
    doc = page_bytes.decode('utf-8')
    e = html.escape
    if (doc.count('<head>') != 1 or doc.count('</head>') != 1 or len(APP_VIEWPORT.findall(doc)) != 1
            or len(APP_TITLE.findall(doc)) != 1 or doc.count(APP_THEME_SCRIPT) != 1):
        raise ValueError('the head of 200.html has no single viewport, title or theme.js script')
    viewport = ('<meta name="viewport" content="width=device-width, initial-scale=1, interactive-widget=resizes-content">'
                f'\n<meta name="theme-color" content="{e(pwa["theme_color"])}">\n'
                + ('' if band else CHAT_BAND_META))
    doc = APP_VIEWPORT.sub(lambda _: viewport, doc, count=1)
    doc = APP_TITLE.sub(lambda _: f'<title>{e(pwa["name"])}</title>', doc, count=1)
    doc = doc.replace(APP_THEME_SCRIPT, (CHAT_PWA_LINKS if with_pwa else '') + CHAT_THEME_SCRIPT, 1)
    if with_pwa:
        doc = doc.replace('</head>', CHAT_HOST_CSS_LINK + '</head>', 1)
    return doc.encode('utf-8')


def chat_app_page(handler, name, pwa):
    """The Chatr app page of the section `name` (appPages), under chat_policy() with the head of the host, or None: the
    caller draws its classic page. A build page with another head is no app page (one log line)."""
    with_pwa = not _servr.public_of(handler)
    band = not handler.tailnet
    try:
        answer = _servr.app_page(handler, name, policy=chat_policy(),
                                 head_transform=lambda raw: chat_app_head(raw, pwa, with_pwa, band))
        if answer is not None:
            answer.headers['Cache-Control'] = 'no-store'
        return answer
    except ValueError as error:
        _servr.log(f'chat app page {name} off: {error}')
        return None


def chat_flags(handler):
    """The flags of the inbox for the address of this request: the public origin gets no rail, no screen, no answer,
    no push and no queue. The classic page and the JSON read of the inbox use the same flags."""
    is_public = bool(_servr.public_of(handler))
    return {
        'rail_enabled': handler.server.rail is not None and not is_public,
        'rail_host': handler.server.rail_host_name,
        'allow_screen': not is_public,
        'allow_question_answer': not is_public,
        'allow_push': not is_public,
        'queue_enabled': not is_public,
    }


def chat_list(handler, match):
    """The inbox page of the section Chatr (chat_front.py): local terminals grouped by space. The app page when
    `appPages` names `chat` (it reads chat_terminals)."""
    pwa = chat_pwa_config()
    answer = chat_app_page(handler, 'chat', pwa)
    if answer is not None:
        return answer
    is_public = bool(_servr.public_of(handler))
    flags = chat_flags(handler)
    body = handler.server.terminals.body(pwa=pwa, **flags)
    scripts = chat_front.INBOX_HEAD if (chat_front.installed() or flags['rail_enabled'] or not is_public) else ''
    return chat_pwa_page(handler, pwa['name'], body, pwa, scripts=scripts, main='chat')


def chat_terminals(handler, match):
    """GET /api/v1/chat/terminals: the inbox of chat_list as data (chat_front.inbox_data): the rows in the order of
    the page, the groups by space, the remote coordinators by machine, the age of the last list, the state of the
    bridge and the flags of the address (chat_flags)."""
    data = handler.server.terminals.data(pwa=chat_pwa_config(), **chat_flags(handler))
    return _servr.Answer(200, json.dumps(data).encode('utf-8'), 'application/json')


def chat_page(handler, match):
    """The thread page of one terminal address (chat_front.py): the live thread of its chat bridge."""
    pwa = chat_pwa_config()
    address = match.group('address')
    is_public = bool(_servr.public_of(handler))
    remote_machine = None
    if chat_front.is_remote_address(address):
        term = handler.server.terminals.remote_coordinator(address)
        if term is None:
            return _servr.not_found()
        remote_machine = term['machine']
    head, body = chat_front.page(
        address,
        pwa=pwa,
        rail_enabled=handler.server.rail is not None and not is_public,
        allow_stop=True,
        allow_screen=False if remote_machine else (not is_public),
        allow_question_answer=not is_public,
        remote_machine=remote_machine,
        tailnet=bool(handler.tailnet),
        queue_enabled=not is_public,
    )
    return chat_pwa_page(handler, f'{address} - {pwa["name"]}', body, pwa, scripts=head,
                         main='chat' if head else 'plain')


def chat_screen_page(handler, match):
    """Standalone read-only screen page for a pane with no chat (`chat: "none"`). Opens no WebSocket and no stream."""
    pwa = chat_pwa_config()
    address = match.group('address')
    if chat_front.is_remote_address(address):
        return _servr.not_found()
    head, body = chat_front.screen_page(address, pwa=pwa)
    return chat_pwa_page(handler, f'Screen {address} - {pwa["name"]}', body, pwa, scripts=head,
                         main='chat' if head else 'plain')


def chat_screen(handler, match):
    """Read-only terminal screen snapshot (`herdr-chat-bridge screen <address>` only)."""
    status, payload = handler.server.screens.snapshot(match.group('address'))
    return _servr.Answer(status, json.dumps(payload).encode('utf-8'), 'application/json')


def chat_api_list(handler, match):
    """GET /chat/api/list (SV1): derived inbox list and open requests as JSON (loopback and tailnet only)."""
    foreign = _servr.same_origin_refusal(handler, origin_needed=False)
    if foreign:
        return _servr.json_error(403, 'FORBIDDEN', foreign)
    status, payload = handler.server.terminals.list_json(pwa=chat_pwa_config())
    return _servr.Answer(status, json.dumps(payload, ensure_ascii=False).encode('utf-8'), 'application/json')


def chat_api_hello(handler, match):
    """GET /chat/api/hello (SV2): contract version, host info, limits and active features (loopback and tailnet only)."""
    foreign = _servr.same_origin_refusal(handler, origin_needed=False)
    if foreign:
        return _servr.json_error(403, 'FORBIDDEN', foreign)
    payload = chat_front.hello_payload(pwa=chat_pwa_config(), rail_enabled=handler.server.rail is not None)
    return _servr.Answer(200, json.dumps(payload, ensure_ascii=False).encode('utf-8'), 'application/json')


def chat_manifest(handler, match):
    """Per-host Web App Manifest for the Chatr phone PWA."""
    pwa = chat_pwa_config()
    return _servr.Answer(200, chat_front.manifest_bytes(pwa), 'application/manifest+json; charset=utf-8')


def chat_host_css(handler, match):
    """Host band and tint CSS custom properties for Chatr pages (safe under style-src 'self')."""
    pwa = chat_pwa_config()
    return _servr.Answer(200, chat_front.host_css_bytes(pwa), 'text/css; charset=utf-8')


def chat_icon_svg(handler, match):
    """Tinted SVG icon for this host's Chatr PWA."""
    pwa = chat_pwa_config()
    return _servr.Answer(200, chat_front.icon_svg_bytes(pwa), 'image/svg+xml')


def chat_icon_png(handler, match):
    """Tinted 192x192 or 512x512 PNG icon for Chrome WebAPK installation."""
    size = 192 if handler.path.split('?', 1)[0] == chat_front.ICON_192_PATH else 512
    pwa = chat_pwa_config()
    return _servr.Answer(200, chat_front.icon_png_bytes(size, pwa), 'image/png')


def chat_sw(handler, match):
    """The service worker of the Chatr PWA (scope `/chat`, no-cache). When `appPages` names `chat` and the active
    build has a worker: the worker of the build (the push handlers of SW_JS, the cache of the shell of the app, the
    version rule). Else the minimal worker SW_JS for installation and push notifications. A rollback (no `chat` in
    `appPages`) serves SW_JS again, and the browser takes it at its next update check."""
    app = _servr.active_app(handler, 'chat')
    found = app.service_worker_response(handler.headers, chat_front.LIST_PATH) if app is not None else None
    if found is not None:
        body, content_type, headers = found
        return _servr.Answer(200, body, content_type, headers)
    return _servr.Answer(200, chat_front.SW_JS, 'text/javascript; charset=utf-8',
                         {'Cache-Control': 'no-cache', 'Service-Worker-Allowed': chat_front.LIST_PATH})


def chat_push_key(handler, match):
    """GET /chat/push/key: VAPID public key when push is enabled on this host, else `{enabled: false}`."""
    if not handler.has_session and not _servr.live_session(handler):
        return _servr.json_error(401, 'UNAUTHORIZED', 'Log in on /login first.')
    foreign = _servr.same_origin_refusal(handler, origin_needed=False)
    if foreign:
        return _servr.json_error(403, 'FORBIDDEN', foreign)
    return _servr.Answer(200, json.dumps(handler.server.push.status_payload()).encode('utf-8'), 'application/json')


def chat_push_subscribe(handler, match):
    """POST /chat/push/subscribe: store one Web Push subscription (mode 0600, max 4)."""
    obj, refusal = _servr.read_json_post(handler, push_front.BODY_LIMIT)
    if refusal is not None:
        return refusal
    if not handler.server.push.enabled():
        return _servr.json_error(503, 'PUSH_DISABLED', 'Push is off on this host.')
    try:
        count = handler.server.push.subscribe(obj)
    except ValueError:
        return _servr.json_error(
            400, 'INVALID_REQUEST',
            'The subscription must have an allowed https push endpoint and valid p256dh/auth keys.')
    except OSError:
        return _servr.json_error(500, 'STORE_ERROR', 'The server could not store the push subscription.')
    return _servr.Answer(200, json.dumps({'ok': True, 'count': count}).encode('utf-8'), 'application/json')


def chat_push_held(handler, match):
    """POST /chat/push/held: whether the server holds this Web Push subscription (the same endpoint and keys). Reads
    only, so the switch of the inbox can show "On" on each load and write nothing."""
    obj, refusal = _servr.read_json_post(handler, push_front.BODY_LIMIT)
    if refusal is not None:
        return refusal
    if not handler.server.push.enabled():
        return _servr.json_error(503, 'PUSH_DISABLED', 'Push is off on this host.')
    try:
        held = handler.server.push.holds(obj)
    except ValueError:
        return _servr.json_error(
            400, 'INVALID_REQUEST',
            'The subscription must have an allowed https push endpoint and valid p256dh/auth keys.')
    return _servr.Answer(200, json.dumps({'ok': True, 'held': held}).encode('utf-8'), 'application/json')


def chat_push_unsubscribe(handler, match):
    """POST /chat/push/unsubscribe: remove one stored Web Push subscription by endpoint."""
    obj, refusal = _servr.read_json_post(handler, push_front.BODY_LIMIT)
    if refusal is not None:
        return refusal
    try:
        removed, count = handler.server.push.unsubscribe(obj.get('endpoint'))
    except ValueError:
        return _servr.json_error(400, 'INVALID_REQUEST', 'The body must name the subscription endpoint.')
    except OSError:
        return _servr.json_error(500, 'STORE_ERROR', 'The server could not update the push subscriptions.')
    return _servr.Answer(200, json.dumps({'ok': True, 'removed': removed, 'count': count}).encode('utf-8'),
                         'application/json')


def _socket_alive(handler):
    """The live-session callback for a WebSocket: re-checks the tailnet config on the serve host, the allowed user
    names for an Authentik login of the public origin (proxy_login), else the login session."""
    if handler.tailnet:
        server, admission = handler.server, handler.tailnet
        return lambda: _servr.tailnet_config(server) == admission
    if handler.proxy_user:
        user = handler.proxy_user
        return lambda: user in (_servr.public_users() or ())
    sid, logins = _servr.session_id(handler), handler.server.logins
    return lambda: logins.alive(sid)


def chat_socket(handler, match):
    """The WebSocket of a thread page. Admission ran in Handler.route; here come the live admin session (the local CLI
    token alone does not pass), the method, the origin, the handshake headers and a free socket. Each refusal is a
    plain answer and starts no bridge. The socket is the whole answer of this request, so this function then returns
    None. The socket lives only as long as the login session of its handshake: it checks the session at each ping
    and before each command goes to the bridge. On the serve host (tailnet_admission), that session is the admission
    of the handshake: the check reads the config again and needs the same serve host and owner login."""
    if not handler.has_session and not _servr.live_session(handler):
        return _servr.json_error(401, 'UNAUTHORIZED', 'Log in on /login first.')
    if handler.command != 'GET':
        return _servr.Answer(405, b'method not allowed\n', headers={'Allow': 'GET'})
    foreign = _servr.same_origin_refusal(handler, origin_needed=True)
    if foreign:
        return _servr.json_error(403, 'FORBIDDEN', foreign)
    address = match.group('address')
    # Only a remote coordinator of the current bridge list opens a socket; it then gets the command set of its origin.
    if chat_front.is_remote_address(address) and handler.server.terminals.remote_coordinator(address) is None:
        return _servr.json_error(404, 'NOT_FOUND', 'No such remote coordinator.')
    if handler.tailnet:
        commands, route = chat_front.TAILNET_COMMANDS, 'tailnet'
    elif _servr.public_of(handler):
        commands, route = chat_front.PUBLIC_COMMANDS, 'public'
    else:
        commands, route = chat_front.COMMANDS, 'local'
    refused = chat_front.serve(handler, address, handler.server.chats, _socket_alive(handler),
                               commands=commands, route=route)
    if refused is None:
        return None
    status, code, message, headers = refused
    answer = _servr.json_error(status, code, message)
    answer.headers.update(headers)
    return answer


def chat_queue(handler, match):
    """The event stream of the open queue (/chat/queue, queue_front.py): the waiting panes and the open owner rows,
    oldest first. The same session as chat_socket; an absent Origin passes (an EventSource of the same origin sends
    none), another one does not. The stream lives only as long as the login session: it checks the session before each
    message and each heartbeat."""
    if not handler.has_session and not _servr.live_session(handler):
        return _servr.json_error(401, 'UNAUTHORIZED', 'Log in on /login first.')
    if handler.command != 'GET':
        return _servr.Answer(405, b'method not allowed\n', headers={'Allow': 'GET'})
    foreign = _servr.same_origin_refusal(handler, origin_needed=False)
    if foreign:
        return _servr.json_error(403, 'FORBIDDEN', foreign)
    if not handler.server.queue.stream(handler, _socket_alive(handler)):
        return _servr.json_error(503, 'BUSY', f'{queue_front.LISTENERS} pages listen to the open queue.')
    return None


def rail_socket(handler, match):
    """The owner-rail WebSocket proxy (/chat/rail/ws). Without ownerRailUpstream, answers 404. Otherwise enforces the
    same admission, Origin, Sec-Fetch-Site and live-session rules as chat_socket."""
    if handler.server.rail is None:
        return _servr.not_found()
    if not handler.has_session and not _servr.live_session(handler):
        return _servr.json_error(401, 'UNAUTHORIZED', 'Log in on /login first.')
    if handler.command != 'GET':
        return _servr.Answer(405, b'method not allowed\n', headers={'Allow': 'GET'})
    foreign = _servr.same_origin_refusal(handler, origin_needed=True)
    if foreign:
        return _servr.json_error(403, 'FORBIDDEN', foreign)
    refused = rail_front.serve(handler, handler.server.rail, _socket_alive(handler))
    if refused is None:
        return None
    status, code, message, headers = refused
    answer = _servr.json_error(status, code, message)
    answer.headers.update(headers)
    return answer


ROUTES = (
    (re.compile(re.escape(chat_front.LIST_PATH)), chat_list),
    (chat_front.PAGE_PATH, chat_page),
    (chat_front.SCREEN_PAGE_PATH, chat_screen_page),
    (chat_front.SOCKET_PATH, chat_socket),
    (chat_front.SCREEN_PATH, chat_screen),
    (re.compile(re.escape(chat_front.API_LIST_PATH)), chat_api_list),
    (re.compile(re.escape(chat_front.API_HELLO_PATH)), chat_api_hello),
    (re.compile(re.escape(chat_front.MANIFEST_PATH)), chat_manifest),
    (re.compile(re.escape(chat_front.HOST_CSS_PATH)), chat_host_css),
    (re.compile(re.escape(chat_front.ICON_SVG_PATH)), chat_icon_svg),
    (re.compile(re.escape(chat_front.ICON_192_PATH)), chat_icon_png),
    (re.compile(re.escape(chat_front.ICON_512_PATH)), chat_icon_png),
    (re.compile(re.escape(chat_front.SW_PATH)), chat_sw),
    (re.compile(re.escape(push_front.KEY_PATH)), chat_push_key),
    (re.compile(re.escape(push_front.SUBSCRIBE_PATH)), chat_push_subscribe),
    (re.compile(re.escape(push_front.UNSUBSCRIBE_PATH)), chat_push_unsubscribe),
    (re.compile(re.escape(push_front.HELD_PATH)), chat_push_held),
    (re.compile(re.escape(rail_front.SOCKET_PATH)), rail_socket),
    (re.compile(re.escape(queue_front.PATH)), chat_queue),
    (re.compile(r'/api/v1/chat/terminals'), chat_terminals),
)

PUBLIC_ROUTES = frozenset((chat_list, chat_page, chat_socket))

# The phone routes that the serve host reaches.
TAILNET_ROUTES = frozenset((chat_list, chat_page, chat_screen_page, chat_socket, chat_screen, chat_api_list,
                            chat_api_hello, chat_manifest, chat_host_css, chat_icon_svg, chat_icon_png, chat_sw,
                            chat_push_key, chat_push_subscribe, chat_push_unsubscribe, chat_push_held, rail_socket,
                            chat_queue))
# The push routes that take a POST (a JSON body). chat_push_held only reads.
PUSH_POST_ROUTES = frozenset((chat_push_subscribe, chat_push_unsubscribe, chat_push_held))

POST_ROUTES = {
    push_front.SUBSCRIBE_PATH: chat_push_subscribe,
    push_front.UNSUBSCRIBE_PATH: chat_push_unsubscribe,
    push_front.HELD_PATH: chat_push_held,
}


def handle_post(handler, path):
    route = POST_ROUTES.get(path)
    return route(handler, None) if route is not None else None


def handle_tailnet(handler, path, raw_target):
    """The serve host: the owner login of tailscale serve is the session, with no cookie, for the Chatr pages
    only. No other check of the login runs for it."""
    refused = _servr.tailnet_admission(handler, path)
    if refused:
        return refused
    handler.has_session = True
    matched = next((route, match) for pattern, route in _servr.ROUTES if (match := pattern.fullmatch(path)))
    route, match = matched
    if route in PUSH_POST_ROUTES:
        return route(handler, match)
    if handler.command not in ('GET', 'HEAD'):
        return _servr.Answer(405, b'method not allowed\n', headers={'Allow': 'GET, HEAD'})
    return route(handler, match)


def _log(message):
    _servr.log(message)


def init_server(server):
    """Attach the phone state (chat sockets, terminals, screens, push, queue, watcher) to `server`."""
    server.chats = chat_front.Chats(_log)
    server.terminals = chat_front.Terminals(_log)
    server.screens = chat_front.Screens(_log)
    server.push = push_front.PushService(state_dir=store_lib.state_dir(), log=_log, pwa_reader=chat_pwa_config,
                                         tailnet_reader=lambda: _servr.tailnet_config(server))
    # The open queue (queue_front.py): the waiting panes and the open owner rows, oldest first. It gets each
    # bridge list of the push watcher, and it runs while a page listens or while push is on.
    server.queue = queue_front.OpenQueue(server.terminals, push=server.push, rail_hub=server.rail, log=_log)
    server.push_watcher = push_watcher.PushWatcher(server.push, rail_hub=server.rail, log=_log,
                                                   on_list=server.queue.observe_list)
    server.push.set_on_change(server.push_changed)


def push_changed(server, count=None):
    """A change of the push subscriptions: the push watcher and the open queue follow it."""
    server.push_watcher.sync(count)
    server.queue.sync()


def make_rail(config_data, config_error):
    """Validate chat PWA config and build the optional owner-rail hub at startup."""
    try:
        if config_data is not None:
            store_lib.chat_pwa_of(config_data)
    except store_lib.ConfigError as pwa_error:
        _servr.log(f'chat pwa defaults used: {pwa_error}')
    upstream = _servr.owner_rail_upstream(config_data, config_error)
    return rail_front.RailHub(*upstream, log=_log) if upstream else None


def startup_log(server):
    server.push.startup_log()


def start_background(server):
    server.push_watcher.sync()
    server.queue.sync()


def stop_before_hub(server):
    server.push_watcher.stop()
    # The list child first: the queue thread can wait in a bridge list, and that ends only at the stop of Terminals.
    server.terminals.stop()
    server.queue.stop()
    server.screens.stop()


def stop_after_hub(server):
    server.chats.stop()
    if server.rail is not None:
        server.rail.stop()

"""The Travelr overview page (/travelr) of servr: drawn by code from one stored JSON file.

Reads `<state dir of servr>/travelr/page.json` (schemaVersion 3), derives counts, initiative state words,
and per-initiative path trees, and returns one static HTML page using the theme tokens of web/theme.css.
No control posts anything; repository cards open folded to workstream rows using HTML <details>.
The same model also gives the JSON reads of /api/v1/travelr/ (json_read; packages/servr/api/openapi.json).
Python 3 standard library only.
"""
import base64
import datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

import artifactr_store as store_lib

SCHEMA_VERSION = 3
DEFAULT_STALE_ISSUE_DAYS = 14
RECENT_SESSION_LIMIT = 8
PAGE_STALE_HOURS = 4
REPO_QUIET_HOURS = 48
MAX_PAGE_BYTES = 10 * 1024 * 1024

ACTIVE_STAGES = (
    ('idea', 'Idea', 'idea'),
    ('planned', 'Planned', 'planned'),
    ('in progress', 'In progress', 'in-progress'),
    ('merged', 'Merged', 'merged'),
    ('released', 'Released', 'released'),
)
OFF_TRACK_STAGES = (
    ('parked', 'Parked', 'parked'),
    ('dropped', 'Dropped', 'dropped'),
)
ALL_STAGES = ACTIVE_STAGES + OFF_TRACK_STAGES
STAGE_META = {key: (label, slug) for key, label, slug in ALL_STAGES}
STAGE_INDEX = {key: idx for idx, (key, _, _) in enumerate(ACTIVE_STAGES)}
BAR_ORDER = ('released', 'merged', 'in progress', 'planned', 'idea', 'parked', 'dropped')
STAGE_SORT_RANK = {stage: idx for idx, stage in enumerate(BAR_ORDER)}
INIT_COLORS = ('teal', 'indigo', 'ochre', 'rose', 'sage')

# O_NONBLOCK: the open of a named pipe with no writer returns at once, and the regular-file check then refuses it.
NOFOLLOW = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
            | getattr(os, 'O_NONBLOCK', 0))
CONTROL_CHARS = re.compile(r'[\x00-\x1f\x7f]')
DATE_ONLY = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
CHECK_SVG = (
    '<svg viewBox="0 0 12 12" class="stop-check" aria-hidden="true">'
    '<path d="M2.5 6.3 L5 8.8 L9.6 3.5" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></path></svg>'
)


def page_path(state_dir=None):
    """The path of the Travelr page JSON file under the servr state directory."""
    base = Path(state_dir) if state_dir is not None else store_lib.state_dir()
    return base / 'travelr' / 'page.json'


def esc(value):
    """HTML-escape any value for text or attribute use."""
    return html.escape('' if value is None else str(value), quote=True)


def safe_href(value):
    """Return `value` when it starts with https://, http://, or a single-slash path, else None."""
    if not isinstance(value, str) or not value or CONTROL_CHARS.search(value):
        return None
    try:
        if value.startswith(('https://', 'http://')):
            parts = urlsplit(value)
            return value if parts.scheme in ('http', 'https') and parts.netloc else None
        if value.startswith('/') and not value.startswith(('//', '/\\')):
            parts = urlsplit(value)
            return value if not parts.scheme and not parts.netloc else None
    except ValueError:
        # An address that `urlsplit` refuses (for example a broken bracket host) shows as text.
        return None
    return None


def link_or_span(text, href, link_class, plain_class=None, title=None):
    """Render an <a> when `href` passes safe_href, else a <span> with escaped text."""
    safe = safe_href(href)
    title_attr = f' title="{esc(title)}"' if title else ''
    if safe:
        extra = ' target="_blank" rel="noopener noreferrer"' if safe.startswith(('https://', 'http://')) else ''
        return f'<a class="{link_class}" href="{esc(safe)}"{extra}{title_attr}>{esc(text)}</a>'
    cls = plain_class or link_class
    return f'<span class="{cls}"{title_attr}>{esc(text)}</span>'


def parse_moment(value):
    """Parse an ISO 8601 UTC timestamp or YYYY-MM-DD date string to a UTC datetime, or None."""
    if not isinstance(value, str) or not value:
        return None
    dt = store_lib.parse_time(value)
    if dt is not None:
        return dt.astimezone(datetime.timezone.utc)
    if DATE_ONLY.fullmatch(value):
        try:
            year, month, day = (int(part) for part in value.split('-'))
            return datetime.datetime(year, month, day, 12, 0, 0, tzinfo=datetime.timezone.utc)
        except ValueError:
            return None
    return None


def days_since(value, now):
    """Non-negative days between `value` and `now`, or None when `value` is not parseable."""
    dt = parse_moment(value)
    if dt is None:
        return None
    return max(0.0, (now - dt).total_seconds() / 86400.0)


def hours_since(value, now):
    """Non-negative hours between `value` and `now`, or None when `value` is not parseable."""
    dt = parse_moment(value)
    if dt is None:
        return None
    return max(0.0, (now - dt).total_seconds() / 3600.0)


def format_exact(value):
    dt = parse_moment(value)
    if dt is None:
        return 'unknown time'
    return dt.strftime('%Y-%m-%d %H:%M UTC')


def format_date_short(value):
    if isinstance(value, str) and DATE_ONLY.fullmatch(value):
        return value
    dt = parse_moment(value)
    if dt is None:
        return ''
    return dt.strftime('%Y-%m-%d')


def format_age(value, now):
    dt = parse_moment(value)
    if dt is None:
        return 'unknown'
    seconds = max(0, round((now - dt).total_seconds()))
    if seconds < 60:
        return 'just now'
    minutes = round(seconds / 60)
    if minutes < 60:
        return f'{minutes}m ago'
    hours = round(minutes / 60)
    if hours < 48:
        return f'{hours}h ago'
    days = round(hours / 24)
    return f'{days}d ago'


def format_compact_age(value, now):
    dt = parse_moment(value)
    if dt is None:
        return 'unknown'
    minutes = max(1, round((now - dt).total_seconds() / 60))
    if minutes < 60:
        return f'{minutes}m'
    hours = round(minutes / 60)
    if hours < 48:
        return f'{hours}h'
    days = round(hours / 24)
    return f'{days}d'


def plural(count, one, many=None):
    word = one if count == 1 else (many or one + 's')
    return f'{count} {word}'


def initiative_state(workstreams, now):
    """Derive the state word of one initiative from its workstreams.

    Rules:
    - `still`: no workstreams, or none changed in 21 days.
    - `nearly done`: each workstream is merged, released, parked or dropped and at least one is not released.
    - `just started`: each workstream is idea or planned.
    - `moving`: a workstream changed in the last 7 days, or else `moving`.
    """
    if not workstreams:
        return 'still'
    known_ages = [age for age in (days_since(ws.get('updatedAt') or ws.get('milestoneDate'), now) for ws in workstreams)
                  if age is not None]
    newest_days = min(known_ages) if known_ages else None
    if newest_days is None or newest_days >= 21:
        return 'still'
    stages = {ws['stage'] for ws in workstreams}
    if stages <= {'merged', 'released', 'parked', 'dropped'} and any(ws['stage'] != 'released' for ws in workstreams):
        return 'nearly done'
    if stages <= {'idea', 'planned'}:
        return 'just started'
    if newest_days <= 7:
        return 'moving'
    return 'moving'


def _invalid_constant(value):
    raise ValueError(f'Non-finite JSON constant: {value}')


def load_page_data(path):
    """Read and validate `page.json`.

    Returns `(status, payload)`:
    - `('missing', None)` when the file does not exist.
    - `('error', message)` when the file cannot be read, is not valid JSON, or lacks schemaVersion 3.
    - `('ok', dict)` on a valid v3 object.
    """
    path = Path(path)
    try:
        fd = os.open(path, NOFOLLOW)
    except FileNotFoundError:
        return 'missing', None
    except OSError:
        return 'error', f'The Travelr data file {path} could not be read.'
    try:
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return 'error', f'The Travelr data file {path} is not a regular file.'
            raw = handle.read(MAX_PAGE_BYTES + 1)
    except OSError:
        return 'error', f'The Travelr data file {path} could not be read.'
    if len(raw) > MAX_PAGE_BYTES:
        return 'error', f'The Travelr data file {path} is larger than {MAX_PAGE_BYTES} bytes.'
    try:
        data = json.loads(raw.decode('utf-8'), parse_constant=_invalid_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return 'error', f'The Travelr data file {path} is not valid JSON.'
    if not isinstance(data, dict):
        return 'error', f'The Travelr data file {path} does not hold a JSON object.'
    version = data.get('schemaVersion')
    if type(version) is not int or version != SCHEMA_VERSION:
        return 'error', f'The Travelr data file {path} does not have schemaVersion {SCHEMA_VERSION}.'
    return 'ok', data


def _as_list(value):
    return value if isinstance(value, list) else []


def _as_str(value, default=''):
    return value if isinstance(value, str) else default


def _normalize_source(raw):
    if not isinstance(raw, dict):
        return None
    label = _as_str(raw.get('label')).strip()
    if not label:
        return None
    return {
        'kind': _as_str(raw.get('kind'), 'ref'),
        'label': label,
        'href': _as_str(raw.get('href')),
    }


def _normalize_issue(raw, default_repo, stale_days, now):
    if not isinstance(raw, dict):
        return None
    num = raw.get('number')
    number = num if type(num) is int else (int(num) if isinstance(num, str) and num.isdigit() else 0)
    state = 'closed' if raw.get('state') == 'closed' else 'open'
    updated_at = _as_str(raw.get('updatedAt'))
    comments_raw = raw.get('comments')
    comments = comments_raw if type(comments_raw) is int and comments_raw >= 0 else 0
    labels = [str(item) for item in _as_list(raw.get('labels')) if isinstance(item, (str, int))]
    repo = _as_str(raw.get('repo')) or default_repo

    stale = None
    if state == 'open':
        raw_stale = raw.get('stale')
        if isinstance(raw_stale, dict):
            kind = _as_str(raw_stale.get('kind'), 'inactive')
            if kind not in ('merged', 'inactive', 'drift'):
                kind = 'inactive'
            days_val = raw_stale.get('days')
            stale = {
                'kind': kind,
                'reason': _as_str(raw_stale.get('reason')) or kind,
                'days': days_val if type(days_val) is int and days_val >= 0 else None,
                'detail': _as_str(raw_stale.get('detail')),
                'evidence': _normalize_source(raw_stale.get('evidence')),
            }
        else:
            age = days_since(updated_at, now)
            if age is not None and int(age) >= stale_days:
                whole = int(age)
                stale = {
                    'kind': 'inactive',
                    'reason': f'no activity for {whole} days',
                    'days': whole,
                    'detail': f'Last change on {format_date_short(updated_at) or updated_at}.',
                    'evidence': None,
                }

    proposed_link = raw.get('linkKind') == 'proposed' or raw.get('proposed') is True
    return {
        'number': number,
        'title': _as_str(raw.get('title')) or 'Untitled issue',
        'state': state,
        'labels': labels,
        'updatedAt': updated_at,
        'comments': comments,
        'href': _as_str(raw.get('href')),
        'repo': repo,
        'stale': stale,
        'proposedLink': proposed_link,
    }


def _repo_anchor_map(repo_names):
    """Map each repo name to a unique, safe HTML id."""
    used = set()
    mapping = {}
    for name in repo_names:
        slug = re.sub(r'[^A-Za-z0-9_-]+', '-', name).strip('-') or 'repo'
        candidate = f'repo-{slug}'
        if candidate in used:
            digest = hashlib.sha256(name.encode('utf-8')).hexdigest()[:6]
            candidate = f'repo-{slug}-{digest}'
        used.add(candidate)
        mapping[name] = candidate
    return mapping


def _sort_ts(value):
    dt = parse_moment(value)
    return dt.timestamp() if dt is not None else -1.0


def _prepare_model(data, now):
    """Normalize validated v3 page.json into derived structures for rendering."""
    stale_days_raw = data.get('staleIssueDays')
    stale_days = stale_days_raw if type(stale_days_raw) is int and stale_days_raw > 0 else DEFAULT_STALE_ISSUE_DAYS
    generated_at = _as_str(data.get('generatedAt'))

    # 1. Sessions (newest first)
    sessions = []
    for raw in _as_list(data.get('sessions')):
        if not isinstance(raw, dict):
            continue
        state = 'update failed' if raw.get('state') == 'update failed' else 'ok'
        sessions.append({
            'sessionKey': _as_str(raw.get('sessionKey')),
            'endedAt': _as_str(raw.get('endedAt')),
            'repo': _as_str(raw.get('repo')),
            'host': _as_str(raw.get('host')),
            'outcome': _as_str(raw.get('outcome')),
            'state': state,
            'source': _normalize_source(raw.get('source')),
        })
    sessions.sort(key=lambda s: (_sort_ts(s['endedAt']), s['sessionKey']), reverse=True)

    # 2. Initiatives (preserve order, assign deterministic accent colors)
    initiatives_raw = []
    init_by_id = {}
    for idx, raw in enumerate(_as_list(data.get('initiatives'))):
        if not isinstance(raw, dict):
            continue
        init_id = _as_str(raw.get('id')).strip()
        if not init_id or init_id == 'unsorted' or init_id in init_by_id:
            continue
        item = {
            'id': init_id,
            'name': _as_str(raw.get('name')) or init_id,
            'goal': _as_str(raw.get('goal')),
            'color': INIT_COLORS[idx % len(INIT_COLORS)],
            'order': idx,
        }
        initiatives_raw.append(item)
        init_by_id[init_id] = item

    # 3. Workstreams
    workstreams = []
    for idx, raw in enumerate(_as_list(data.get('workstreams'))):
        if not isinstance(raw, dict):
            continue
        raw_stage = _as_str(raw.get('stage'), 'idea')
        stage = raw_stage if raw_stage in STAGE_META else 'idea'
        raw_init = _as_str(raw.get('initiative'), 'unsorted')
        init_obj = init_by_id.get(raw_init)
        init_id = init_obj['id'] if init_obj else 'unsorted'
        ws_repos = []
        for rn in _as_list(raw.get('repos')):
            if isinstance(rn, str) and rn and rn not in ws_repos:
                ws_repos.append(rn)
        primary_repo = ws_repos[0] if ws_repos else ''
        issues = []
        for raw_iss in _as_list(raw.get('issues')):
            norm = _normalize_issue(raw_iss, primary_repo, stale_days, now)
            if norm is not None:
                issues.append(norm)
        next_step = _as_str(raw.get('nextStep')).strip() or 'unknown'
        stage_note = _as_str(raw.get('stageNote')).strip() or None
        workstreams.append({
            'id': _as_str(raw.get('id')) or f'ws-{idx}',
            'title': _as_str(raw.get('title')) or 'Untitled workstream',
            'purpose': _as_str(raw.get('purpose')),
            'stage': stage,
            'stageNote': stage_note,
            'initiative': init_id,
            'initiativeName': init_obj['name'] if init_obj else 'Unsorted',
            'initiativeColor': init_obj['color'] if init_obj else 'none',
            'repos': ws_repos,
            'primaryRepo': primary_repo,
            'milestone': _as_str(raw.get('milestone')).strip() or None,
            'milestoneDate': _as_str(raw.get('milestoneDate')).strip() or None,
            'milestoneSource': _normalize_source(raw.get('milestoneSource')),
            'nextStep': next_step,
            'updatedAt': _as_str(raw.get('updatedAt')),
            'issues': issues,
        })

    # 4. Repos (from data.repos plus any repo named on a workstream)
    repos_by_name = {}
    repo_order = []
    for raw in _as_list(data.get('repos')):
        if not isinstance(raw, dict):
            continue
        name = _as_str(raw.get('name')).strip()
        if not name or name in repos_by_name:
            continue
        unsorted_issues = []
        for raw_iss in _as_list(raw.get('unsortedIssues')):
            norm = _normalize_issue(raw_iss, name, stale_days, now)
            if norm is not None:
                unsorted_issues.append(norm)
        issues_state = _as_str(raw.get('issuesState')).strip() or None
        if issues_state not in ('ok', 'error', 'no-token', 'no-tracker', 'not-read'):
            issues_state = None
        repos_by_name[name] = {
            'name': name,
            'lastSessionAt': _as_str(raw.get('lastSessionAt')),
            'unsortedIssues': unsorted_issues,
            'issuesReadAt': _as_str(raw.get('issuesReadAt')) or None,
            'issuesState': issues_state,
            'issuesError': _as_str(raw.get('issuesError')).strip() or None,
            'issuesErrorAt': _as_str(raw.get('issuesErrorAt')).strip() or None,
        }
        repo_order.append(name)

    for ws in workstreams:
        for rn in ws['repos']:
            if rn not in repos_by_name:
                repos_by_name[rn] = {
                    'name': rn,
                    'lastSessionAt': ws['updatedAt'],
                    'unsortedIssues': [],
                    'issuesReadAt': None,
                    'issuesState': None,
                    'issuesError': None,
                    'issuesErrorAt': None,
                }
                repo_order.append(rn)

    # Derive hosts, failed status, and attached workstreams per repo
    sessions_by_repo = {}
    for s in sessions:
        if s['repo']:
            sessions_by_repo.setdefault(s['repo'], []).append(s)

    repos = []
    for name in repo_order:
        r = repos_by_name[name]
        repo_sessions = sessions_by_repo.get(name, [])
        hosts = sorted({s['host'] for s in repo_sessions if s['host']})
        latest_session = repo_sessions[0] if repo_sessions else None
        is_failed = latest_session is not None and latest_session['state'] == 'update failed'
        last_session_at = r['lastSessionAt'] or (latest_session['endedAt'] if latest_session else '')
        session_hours = hours_since(last_session_at, now)
        is_quiet = (not is_failed) and (session_hours is None or session_hours >= REPO_QUIET_HOURS)

        repo_ws = [ws for ws in workstreams if name in ws['repos']]
        repo_ws.sort(key=lambda w: (STAGE_SORT_RANK.get(w['stage'], 99), -_sort_ts(w['updatedAt'] or w['milestoneDate'])))

        ws_issues_for_repo = []
        for w in repo_ws:
            for iss in w['issues']:
                if not iss['repo'] or iss['repo'] == name:
                    ws_issues_for_repo.append(iss)
        all_repo_issues = ws_issues_for_repo + r['unsortedIssues']
        stale_count = sum(1 for iss in all_repo_issues if iss['stale'] is not None)

        active_for_next = [w for w in repo_ws if w['stage'] not in ('parked', 'dropped')]
        active_for_next.sort(key=lambda w: _sort_ts(w['updatedAt'] or w['milestoneDate']), reverse=True)
        next_step = next((w['nextStep'] for w in active_for_next if w['nextStep'] and w['nextStep'] != 'unknown'),
                         'unknown')

        repos.append({
            **r,
            'hosts': hosts,
            'lastSessionAt': last_session_at,
            'latestSession': latest_session,
            'isFailed': is_failed,
            'isQuiet': is_quiet,
            'workstreams': repo_ws,
            'issueCount': len(all_repo_issues),
            'staleCount': stale_count,
            'nextStep': next_step,
        })
    repos.sort(key=lambda r: (_sort_ts(r['lastSessionAt']), r['name']), reverse=True)
    anchors = _repo_anchor_map([r['name'] for r in repos])

    # 5. All unique issues across page + index by (repo, number)
    all_issues = []
    issue_href_by_key = {}
    for ws in workstreams:
        for iss in ws['issues']:
            all_issues.append(iss)
            if iss['repo'] and iss['number'] and iss['href']:
                issue_href_by_key[(iss['repo'], iss['number'])] = iss['href']
    for r in repos:
        for iss in r['unsortedIssues']:
            all_issues.append(iss)
            if iss['repo'] and iss['number'] and iss['href']:
                issue_href_by_key[(iss['repo'], iss['number'])] = iss['href']

    stale_issues = [iss for iss in all_issues if iss['stale'] is not None]

    # 6. Proposed updates
    proposals = []
    for idx, raw in enumerate(_as_list(data.get('proposedUpdates'))):
        if not isinstance(raw, dict):
            continue
        repo = _as_str(raw.get('repo'))
        num = raw.get('issueNumber')
        issue_num = num if type(num) is int else (int(num) if isinstance(num, str) and num.isdigit() else 0)
        issue_href = _as_str(raw.get('issueHref')) or issue_href_by_key.get((repo, issue_num), '')
        proposals.append({
            'id': _as_str(raw.get('id')) or f'prop-{idx}',
            'kind': _as_str(raw.get('kind'), 'progress comment'),
            'repo': repo,
            'issueNumber': issue_num,
            'issueHref': issue_href,
            'issueTitle': _as_str(raw.get('issueTitle')),
            'staleReason': _as_str(raw.get('staleReason')),
            'evidence': _normalize_source(raw.get('evidence')),
            'draftLines': _as_str(raw.get('draftLines')),
        })

    # 7. Initiative blocks + Unsorted block
    def build_init_block(meta, ws_list, is_unsorted=False):
        ordered = sorted(ws_list, key=lambda w: (STAGE_SORT_RANK.get(w['stage'], 99),
                                                 -_sort_ts(w['updatedAt'] or w['milestoneDate'])))
        counts = {stage: 0 for stage in BAR_ORDER}
        repo_list = []
        latest_ws = None
        latest_ts = -1.0
        issue_total = 0
        stale_total = 0
        dim_total = 0
        for w in ordered:
            counts[w['stage']] += 1
            for rn in w['repos']:
                if rn not in repo_list:
                    repo_list.append(rn)
            if w['stage'] in ('parked', 'dropped'):
                dim_total += 1
            issue_total += len(w['issues'])
            stale_total += sum(1 for iss in w['issues'] if iss['stale'] is not None)
            ts = _sort_ts(w['updatedAt'] or w['milestoneDate'])
            if ts > latest_ts:
                latest_ts = ts
                latest_ws = w
        total = len(ordered)
        active_total = total - counts['parked'] - counts['dropped']
        landed = counts['released'] + counts['merged']
        state_word = None if is_unsorted else initiative_state(ordered, now)
        return {
            **meta,
            'isUnsorted': is_unsorted,
            'workstreams': ordered,
            'repos': repo_list,
            'counts': counts,
            'total': total,
            'activeTotal': active_total,
            'landed': landed,
            'issueTotal': issue_total,
            'staleTotal': stale_total,
            'dimTotal': dim_total,
            'latestWs': latest_ws,
            'latestTs': latest_ts,
            'stateWord': state_word,
        }

    init_blocks = [
        build_init_block(init, [w for w in workstreams if w['initiative'] == init['id']], False)
        for init in initiatives_raw
    ]
    init_blocks.sort(key=lambda b: (-b['latestTs'], b['order']))
    unsorted_block = build_init_block(
        {'id': 'unsorted', 'name': 'Unsorted', 'goal': 'Workstreams outside a named initiative.',
         'color': 'none', 'order': len(initiatives_raw)},
        [w for w in workstreams if w['initiative'] == 'unsorted'],
        True,
    )

    return {
        'generatedAt': generated_at,
        'staleIssueDays': stale_days,
        'sessions': sessions,
        'initiatives': init_blocks,
        'unsorted': unsorted_block,
        'workstreams': workstreams,
        'repos': repos,
        'anchors': anchors,
        'allIssues': all_issues,
        'staleIssues': stale_issues,
        'proposals': proposals,
    }


def _render_source_link(src):
    if not src:
        return ''
    title = f'Source ({src["kind"]}): {src["label"]}'
    return ' ' + link_or_span(src['label'], src['href'], 'src-link', 'src-plain', title=title)


def _render_short_stale_tag(stale, default_days):
    if not stale:
        return ''
    kind = stale['kind']
    if kind == 'merged':
        return '<span class="tree-stale-tag reason-merged">Stale: merged</span>'
    if kind == 'drift':
        return '<span class="tree-stale-tag reason-drift">Stale: text drift</span>'
    days = stale['days'] if stale['days'] is not None else default_days
    return f'<span class="tree-stale-tag reason-inactive">Stale: {days}d quiet</span>'


def _render_session_row(s, anchors, now):
    failed = s['state'] == 'update failed'
    row_cls = 'session-row is-failed' if failed else 'session-row'
    time_html = (f'<time class="session-time" datetime="{esc(s["endedAt"])}" '
                 f'title="{esc(format_exact(s["endedAt"]))}">{esc(format_age(s["endedAt"], now))}</time>')
    repo = s['repo'] or 'unknown'
    if s['repo'] and s['repo'] in anchors:
        repo_html = (f'<a class="repo-pill" href="#{esc(anchors[s["repo"]])}" '
                     f'title="Jump to {esc(repo)} card">{esc(repo)}</a>')
    else:
        repo_html = f'<span class="repo-pill">{esc(repo)}</span>'
    host_html = f'<span class="session-host">{esc(s["host"])}</span>'
    outcome_text = s['outcome'] or ('Session update failed.' if failed else 'No outcome recorded.')
    outcome_html = f'<span class="session-outcome">{esc(outcome_text)}{_render_source_link(s["source"])}</span>'
    badge_html = ('<span class="session-state-failed">update failed</span>'
                  if failed else '<span class="session-state-spacer" aria-hidden="true"></span>')
    return f'<li class="{row_cls}">{time_html}{repo_html}{host_html}{outcome_html}{badge_html}</li>'


def _render_sessions_section(model, now):
    sessions = model['sessions']
    hosts = sorted({s['host'] for s in sessions if s['host']})
    failed_count = sum(1 for s in sessions if s['state'] == 'update failed')
    gen_hours = hours_since(model['generatedAt'], now)
    page_is_stale = gen_hours is not None and gen_hours >= PAGE_STALE_HOURS

    if not sessions:
        meta = 'No finished sessions'
    else:
        host_part = f' across {plural(len(hosts), "host")}' if hosts else ''
        meta = f'{plural(len(sessions), "finished coordinator session")}{host_part}'

    if model['generatedAt']:
        age = format_age(model['generatedAt'], now)
        if page_is_stale:
            fresh_text = f'Stale: updated {age}'
        elif failed_count:
            fresh_text = f'Updated {age} ({failed_count} failed)'
        else:
            fresh_text = f'Updated {age}'
        fresh_cls = 'freshness-chip is-stale' if (page_is_stale or failed_count) else 'freshness-chip'
        fresh_html = (f'<span class="{fresh_cls}" title="Snapshot generated {esc(format_exact(model["generatedAt"]))}">'
                      f'{esc(fresh_text)}</span>')
    else:
        fresh_html = ''

    banner_html = ''
    if page_is_stale:
        banner_html = (
            '<div class="page-stale" role="status">'
            f'Page data is stale: last refreshed {esc(format_age(model["generatedAt"], now))} '
            f'({esc(format_exact(model["generatedAt"]))}).'
            '</div>'
        )

    if not sessions:
        body = '<p class="panel-empty">No session is processed yet.</p>'
    else:
        first_rows = '\n'.join(_render_session_row(s, model['anchors'], now) for s in sessions[:RECENT_SESSION_LIMIT])
        body = f'<ol class="session-list">\n{first_rows}\n</ol>'
        rest = sessions[RECENT_SESSION_LIMIT:]
        if rest:
            rest_rows = '\n'.join(_render_session_row(s, model['anchors'], now) for s in rest)
            body += (
                '\n<details class="sessions-more">'
                f'<summary class="sessions-more-toggle">all ({len(rest)} more)</summary>'
                f'<ol class="session-list session-list-rest">\n{rest_rows}\n</ol>'
                '</details>'
            )

    return (
        f'{banner_html}\n'
        '<section id="sec-sessions" class="surface-panel" aria-labelledby="summary-heading">\n'
        '<div class="panel-head">\n'
        '<h2 id="summary-heading">Recent sessions</h2>\n'
        f'<span class="panel-meta">{esc(meta)}</span>\n'
        f'<div class="panel-actions">{fresh_html}</div>\n'
        '</div>\n'
        f'{body}\n'
        '</section>'
    )


def _render_initiative_tree(block, anchors, stale_days):
    if not block['workstreams']:
        return (
            '<div class="init-tree-band">'
            '<p class="tree-empty">No workstreams assigned yet.</p>'
            '</div>'
        )

    branches = []
    for w in block['workstreams']:
        stage_label, _ = STAGE_META[w['stage']]
        is_dim = w['stage'] in ('parked', 'dropped')
        multi = len(w['repos']) > 1
        repo_tags = ''.join(
            f'<span class="tree-repo-tag{" is-cross" if multi else ""}">{esc(rn)}</span>'
            for rn in w['repos']
        )
        note_tag = (f'<span class="stage-note-pill">{esc(w["stageNote"])}</span>'
                    if w['stageNote'] else '')
        if w['primaryRepo'] and w['primaryRepo'] in anchors:
            name_html = (f'<a class="tree-ws-name" href="#{esc(anchors[w["primaryRepo"]])}" '
                         f'title="Jump to {esc(w["primaryRepo"])} card">{esc(w["title"])}</a>')
        else:
            name_html = f'<span class="tree-ws-name is-plain">{esc(w["title"])}</span>'

        ws_node = (
            '<div class="tree-ws-node">'
            f'<div class="tree-ws-meta"><span class="tree-stage-pill">{esc(stage_label)}</span>'
            f'{repo_tags}{note_tag}</div>'
            f'{name_html}'
            '</div>'
        )

        if not w['issues']:
            issue_part = (
                '<span class="tree-issue-stub is-empty" aria-hidden="true"></span>'
                '<span class="tree-no-issue">no issue</span>'
            )
        else:
            leaves = []
            for iss in w['issues']:
                leaf_cls = ['tree-issue-leaf']
                if iss['state'] == 'closed':
                    leaf_cls.append('is-closed')
                if iss['stale']:
                    kind = iss['stale']['kind']
                    leaf_cls.append('is-stale-merged' if kind == 'merged'
                                    else 'is-stale-drift' if kind == 'drift' else 'is-stale')
                repo_prefix = (f'<span class="tree-issue-repo">{esc(iss["repo"])}</span>'
                               if multi and iss['repo'] else '')
                num_html = link_or_span(f'#{iss["number"]}', iss['href'], 'issue-num-link', 'issue-num-plain')
                closed_pill = ('<span class="issue-state-pill closed">closed</span>'
                               if iss['state'] == 'closed' else '')
                proposed_pill = ('<span class="proposed-link-tag">proposed link</span>'
                                 if iss['proposedLink'] else '')
                stale_tag = _render_short_stale_tag(iss['stale'], stale_days)
                leaves.append(
                    '<li class="tree-issue-branch">'
                    '<span class="tree-issue-gutter" aria-hidden="true"></span>'
                    '<div class="tree-issue-slot">'
                    f'<div class="{" ".join(leaf_cls)}">'
                    f'<span class="issue-dot {iss["state"]}" title="Issue {iss["state"]}" aria-hidden="true"></span>'
                    f'{repo_prefix}{num_html}'
                    f'<span class="tree-issue-title">{esc(iss["title"])}</span>'
                    f'{closed_pill}{proposed_pill}{stale_tag}'
                    '</div></div></li>'
                )
            issue_part = (
                '<span class="tree-issue-stub" aria-hidden="true"></span>'
                f'<ul class="tree-issue-list" aria-label="Issues for {esc(w["title"])}">'
                + ''.join(leaves) + '</ul>'
            )

        branches.append(
            f'<li class="tree-ws-branch{" is-dim" if is_dim else ""}" data-stage="{esc(w["stage"])}">'
            '<span class="tree-ws-gutter" aria-hidden="true"></span>'
            f'<div class="tree-ws-body">{ws_node}{issue_part}</div>'
            '</li>'
        )

    root_sub = [f'{block["activeTotal"]} active']
    if block['dimTotal']:
        root_sub.append(f'{block["dimTotal"]} dim')
    head_parts = [plural(block['total'], 'branch', 'branches'), plural(block['issueTotal'], 'issue')]
    if block['staleTotal']:
        head_parts.append(f'{block["staleTotal"]} stale')
    if block['dimTotal']:
        head_parts.append(f'{block["dimTotal"]} parked or dropped')

    return (
        '<div class="init-tree-band">'
        '<div class="tree-band-head">'
        '<span class="tree-band-title">Paths pursued (initiative -&gt; workstream -&gt; issue)</span>'
        f'<span>{esc(" · ".join(head_parts))}</span>'
        '</div>'
        f'<div class="branch-tree" role="group" aria-label="Path tree for {esc(block["name"])}">'
        '<div class="tree-root-box">'
        f'<span class="tree-root-label">{esc(block["name"])}</span>'
        f'<span class="tree-root-sub">{esc(" · ".join(root_sub))}</span>'
        '</div>'
        '<span class="tree-root-stub" aria-hidden="true"></span>'
        f'<ul class="tree-ws-list">{"".join(branches)}</ul>'
        '</div></div>'
    )


def _render_initiatives_section(model, now):
    legend_items = []
    for stage in BAR_ORDER:
        label, slug = STAGE_META[stage]
        legend_items.append(
            f'<li><span class="leg-line leg-{slug}" aria-hidden="true"></span>{esc(label)}</li>'
        )

    moving_count = sum(1 for b in model['initiatives'] if b['stateWord'] != 'still')
    still_count = sum(1 for b in model['initiatives'] if b['stateWord'] == 'still')
    dim_total = sum(1 for w in model['workstreams'] if w['stage'] in ('parked', 'dropped'))
    meta = f'{moving_count} moving, {still_count} standing still · {dim_total} parked or dropped kept dim'

    state_labels = {
        'moving': ('moving', 'Moving'),
        'still': ('still', 'Still'),
        'nearly done': ('nearly-done', 'Nearly done'),
        'just started': ('just-started', 'Just started'),
    }

    blocks_html = []
    for block in [*model['initiatives'], model['unsorted']]:
        cls = ['init-block']
        if block['isUnsorted']:
            cls.append('is-unsorted')
        elif block['stateWord'] == 'still':
            cls.append('is-still')

        badge_html = ''
        if not block['isUnsorted'] and block['stateWord'] in state_labels:
            slug, label = state_labels[block['stateWord']]
            badge_html = f'<span class="init-status-badge {slug}">{esc(label)}</span>'

        goal_html = f'<p class="init-summary">{esc(block["goal"])}</p>' if block['goal'] else ''
        repos_html = ('<div class="init-repos">'
                      + ''.join(f'<span class="mini-repo-tag">{esc(r)}</span>' for r in block['repos'])
                      + '</div>') if block['repos'] else ''
        ident_col = (
            '<div class="init-ident">'
            f'<div class="init-title-line"><h3 class="init-name">{esc(block["name"])}</h3>{badge_html}</div>'
            f'{goal_html}{repos_html}'
            '</div>'
        )

        # Progress column
        done_text = (f'{block["landed"]} of {block["activeTotal"]} active merged or released'
                     if block['activeTotal'] else 'No active workstreams')
        ws_summary = f'{plural(block["total"], "workstream")} · {plural(block["issueTotal"], "issue")}'
        seg_cells = []
        for w in block['workstreams']:
            label, slug = STAGE_META[w['stage']]
            repo_join = ' + '.join(w['repos']) if w['repos'] else 'no repo'
            seg_cells.append(
                f'<span class="seg-cell seg-{slug}" '
                f'title="{esc(w["title"])} ({esc(repo_join)}) - {esc(label)}"></span>'
            )
        seg_bar = (f'<div class="seg-bar" role="img" aria-label="{plural(block["total"], "workstream")} by stage">'
                   + ''.join(seg_cells) + '</div>')
        stage_counts = []
        for stage in BAR_ORDER:
            n = block['counts'][stage]
            if not n:
                continue
            label, slug = STAGE_META[stage]
            stage_counts.append(
                f'<span class="stage-count-item">'
                f'<span class="st-swatch st-swatch-{slug}" aria-hidden="true"></span>'
                f'<strong>{n}</strong> {esc(label.lower())}</span>'
            )
        progress_col = (
            '<div class="init-progress">'
            f'<div class="init-progress-head"><span class="init-done-ratio">{esc(done_text)}</span>'
            f'<span class="init-ws-total">{esc(ws_summary)}</span></div>'
            f'{seg_bar}'
            f'<div class="init-stage-counts">{"".join(stage_counts)}</div>'
            '</div>'
        )

        # Movement column
        latest = block['latestWs']
        if latest:
            moment_val = latest['updatedAt'] or latest['milestoneDate'] or ''
            age_str = format_age(moment_val, now)
            age_hrs = hours_since(moment_val, now)
            if not block['isUnsorted'] and block['stateWord'] == 'still':
                move_age = f'Still {age_str.removesuffix(" ago")}'
                move_cls = 'move-age still'
            else:
                move_age = f'Moved {age_str}'
                move_cls = 'move-age fresh' if (age_hrs is not None and age_hrs < 24) else 'move-age recent'
            date_short = format_date_short(latest['milestoneDate'] or latest['updatedAt'])
            date_html = f'<time class="move-date" datetime="{esc(date_short)}">{esc(date_short)}</time>' if date_short else ''
            prefix = f'{latest["primaryRepo"]} / {latest["title"]}: ' if latest['primaryRepo'] else f'{latest["title"]}: '
            ms_text = latest['milestone'] or 'No milestone recorded yet.'
            detail_html = (
                f'<p class="move-detail"><span class="move-ws">{esc(prefix)}</span>'
                f'{esc(ms_text)}{_render_source_link(latest["milestoneSource"])}</p>'
            )
        else:
            move_age = 'No activity yet'
            move_cls = 'move-age still'
            date_html = ''
            detail_html = '<p class="move-detail">No milestone recorded yet.</p>'

        move_col = (
            '<div class="init-movement">'
            f'<div class="move-head"><span class="{move_cls}">{esc(move_age)}</span>{date_html}</div>'
            f'{detail_html}'
            '</div>'
        )

        blocks_html.append(
            f'<article class="{" ".join(cls)}" data-color="{esc(block["color"])}">'
            f'<div class="init-row">{ident_col}{progress_col}{move_col}</div>'
            f'{_render_initiative_tree(block, model["anchors"], model["staleIssueDays"])}'
            '</article>'
        )

    return (
        '<section id="sec-initiatives" class="surface-panel" aria-labelledby="initiatives-heading">\n'
        '<div class="panel-head">\n'
        '<h2 id="initiatives-heading">Initiatives and path trees</h2>\n'
        f'<span class="panel-meta">{esc(meta)}</span>\n'
        '<div class="panel-actions">'
        f'<ul class="stage-legend" aria-label="Branch color and line style legend">{"".join(legend_items)}</ul>'
        '</div>\n'
        '</div>\n'
        f'<div class="initiatives-list">{"".join(blocks_html)}</div>\n'
        '</section>'
    )


def _render_side_column(model):
    all_issues = model['allIssues']
    stale_issues = model['staleIssues']
    proposals = model['proposals']
    stale_days = model['staleIssueDays']

    merged_n = sum(1 for i in stale_issues if i['stale']['kind'] == 'merged')
    inactive_n = sum(1 for i in stale_issues if i['stale']['kind'] == 'inactive')
    drift_n = sum(1 for i in stale_issues if i['stale']['kind'] == 'drift')

    if stale_issues:
        quick_items = []
        for iss in stale_issues:
            label = f'{iss["repo"]}#{iss["number"]}' if iss['repo'] else f'#{iss["number"]}'
            ref_html = link_or_span(label, iss['href'], 'issue-num-link', 'issue-num-plain')
            quick_items.append(
                f'<li class="stale-quick-item">{ref_html}'
                f'<span class="stale-quick-reason">{esc(iss["stale"]["reason"])}</span></li>'
            )
        quick_html = f'<ul class="stale-quick-list">{"".join(quick_items)}</ul>'
    else:
        quick_html = '<p class="side-empty">No stale issues flagged.</p>'

    stale_panel = (
        '<section class="stale-glance" aria-labelledby="stale-glance-heading">'
        '<div class="stale-glance-head">'
        '<h2 id="stale-glance-heading">Stale issues</h2>'
        f'<span class="stale-total-pill">{len(stale_issues)} of {len(all_issues)}</span>'
        '</div>'
        '<div class="stale-reasons-grid">'
        f'<div class="stale-stat s-merged"><span class="stale-stat-num">{merged_n}</span>'
        '<span class="stale-stat-lbl">open, work merged</span></div>'
        f'<div class="stale-stat s-inactive"><span class="stale-stat-num">{inactive_n}</span>'
        f'<span class="stale-stat-lbl">quiet {stale_days}d+</span></div>'
        f'<div class="stale-stat s-drift"><span class="stale-stat-num">{drift_n}</span>'
        '<span class="stale-stat-lbl">text no longer fits</span></div>'
        '</div>'
        f'{quick_html}'
        '</section>'
    )

    prop_meta = f'{plural(len(proposals), "draft")} for {plural(len(stale_issues), "stale issue")}'
    if proposals:
        prop_cards = []
        for p in proposals:
            if p['kind'] == 'close with evidence':
                kind_cls, kind_label = 'kind-close', 'Close with evidence'
            elif p['kind'] == 'new text':
                kind_cls, kind_label = 'kind-rewrite', 'New text'
            else:
                kind_cls, kind_label = 'kind-comment', 'Progress comment'
            num_html = link_or_span(f'#{p["issueNumber"]}', p['issueHref'], 'issue-num-link', 'issue-num-plain')
            ev_html = (' · ' + _render_source_link(p['evidence']).lstrip()) if p['evidence'] else ''
            prop_cards.append(
                '<li class="proposal-card">'
                '<div class="prop-top">'
                f'<span class="prop-kind {kind_cls}">{esc(kind_label)}</span>'
                f'<span class="prop-issue-ref"><span class="prop-repo">{esc(p["repo"])}</span>{num_html}</span>'
                '</div>'
                f'<p class="prop-title">{esc(p["issueTitle"])}</p>'
                f'<p class="prop-reason">Reason: {esc(p["staleReason"])}{ev_html}</p>'
                f'<blockquote class="prop-draft">{esc(p["draftLines"])}</blockquote>'
                '</li>'
            )
        prop_body = f'<ol class="proposal-list">{"".join(prop_cards)}</ol>'
    else:
        prop_body = '<p class="side-empty">No proposed tracker updates.</p>'

    proposals_panel = (
        '<section class="proposals-panel" aria-labelledby="proposals-heading">'
        '<div class="panel-head">'
        '<h2 id="proposals-heading">Proposed tracker updates</h2>'
        f'<span class="panel-meta">{esc(prop_meta)}</span>'
        '</div>'
        '<div class="readonly-banner">'
        '<strong>Read-only view.</strong> Nothing is posted from this page; a coordinator posts a draft only on your word.'
        '</div>'
        f'{prop_body}'
        '</section>'
    )

    return (
        '<aside id="sec-proposals" class="workspace-side" aria-label="Stale issues and proposed tracker updates">\n'
        f'{stale_panel}\n'
        f'{proposals_panel}\n'
        '</aside>'
    )


def _render_stage_track(stage):
    idx = STAGE_INDEX.get(stage, 0)
    stops = []
    for i, (key, label, _) in enumerate(ACTIVE_STAGES):
        state_cls = 'is-passed' if i < idx else ('is-current' if i == idx else 'is-future')
        inner = CHECK_SVG if (i == idx and stage == 'released') else ''
        suffix = ' (current)' if i == idx else ''
        stops.append(
            f'<span class="track-stop {state_cls}" title="{esc(label + suffix)}">'
            f'<span class="stop-node">{inner}</span></span>'
        )
    fill = '<span class="stage-track-fill" aria-hidden="true"></span>' if idx > 0 else ''
    return (
        f'<div class="stage-track" data-stage="{esc(stage)}" role="img" '
        f'aria-label="Stage: {esc(stage)} ({idx + 1} of {len(ACTIVE_STAGES)})">'
        f'{fill}{"".join(stops)}</div>'
    )


def _render_issue_row(iss):
    cls = ['issue-row']
    if iss['state'] == 'closed':
        cls.append('is-closed')
    if iss['stale']:
        kind = iss['stale']['kind']
        cls.append('is-stale-merged' if kind == 'merged'
                   else 'is-stale-drift' if kind == 'drift' else 'is-stale-inactive')
    num_html = link_or_span(f'#{iss["number"]}', iss['href'], 'issue-num-link', 'issue-num-plain')
    labels_html = ('<span class="issue-labels">'
                   + ''.join(f'<span class="issue-label">{esc(lbl)}</span>' for lbl in iss['labels'])
                   + '</span>') if iss['labels'] else ''
    proposed_html = ('<span class="proposed-link-tag">proposed link</span>'
                     if iss['proposedLink'] else '')
    date_short = format_date_short(iss['updatedAt']) or iss['updatedAt']
    date_html = (f'<time class="issue-date" datetime="{esc(iss["updatedAt"])}">updated {esc(date_short)}</time>'
                 if date_short else '')
    main_line = (
        '<div class="issue-row-main">'
        f'{num_html}'
        f'<span class="issue-state-pill {iss["state"]}">{iss["state"]}</span>'
        f'<span class="issue-title">{esc(iss["title"])}</span>'
        f'{proposed_html}{labels_html}'
        f'<span class="issue-meta-end"><span>{esc(plural(iss["comments"], "comment"))}</span>{date_html}</span>'
        '</div>'
    )
    stale_html = ''
    if iss['stale']:
        kind = iss['stale']['kind']
        badge_cls = 'reason-merged' if kind == 'merged' else ('reason-drift' if kind == 'drift' else 'reason-inactive')
        detail_html = f'<span class="stale-detail-text">- {esc(iss["stale"]["detail"])}</span>' if iss['stale']['detail'] else ''
        ev_html = _render_source_link(iss['stale']['evidence'])
        stale_html = (
            '<div class="issue-stale-line">'
            f'<span class="stale-badge {badge_cls}">Stale</span>'
            f'<span class="stale-reason-text">{esc(iss["stale"]["reason"])}</span>'
            f'{detail_html}{ev_html}'
            '</div>'
        )
    return f'<li class="{" ".join(cls)}">{main_line}{stale_html}</li>'


def _render_workstream_item(w, repo_name):
    is_parked = w['stage'] == 'parked'
    is_dropped = w['stage'] == 'dropped'
    is_off_track = is_parked or is_dropped
    stage_label, stage_slug = STAGE_META[w['stage']]

    if w['initiative'] == 'unsorted':
        init_tag = '<span class="ws-init-tag is-unsorted">Unsorted</span>'
    else:
        init_tag = (f'<span class="ws-init-tag"><span class="t-dot" aria-hidden="true"></span>'
                    f'{esc(w["initiativeName"])}</span>')

    other_repos = [rn for rn in w['repos'] if rn != repo_name]
    cross_tag = (f'<span class="ws-cross-tag">also in {esc(", ".join(other_repos))}</span>'
                 if other_repos else '')
    note_tag = (f'<span class="stage-note-pill">{esc(w["stageNote"])}</span>'
                if w['stageNote'] else '')

    repo_issues = [iss for iss in w['issues'] if not iss['repo'] or iss['repo'] == repo_name]
    stale_n = sum(1 for iss in repo_issues if iss['stale'] is not None)

    if repo_issues:
        stale_cue = f' · <span class="ws-issues-stale">{stale_n} stale</span>' if stale_n else ''
        fold_badge = (
            '<span class="ws-issues-toggle">'
            '<span class="fold-caret" aria-hidden="true"></span>'
            f'{esc(plural(len(repo_issues), "issue"))}{stale_cue}'
            '</span>'
        )
    else:
        fold_badge = '<span class="no-issue-pill">no issue</span>'

    purpose_html = f'<p class="ws-purpose">{esc(w["purpose"])}</p>' if w['purpose'] else ''
    next_html = (f'<p class="ws-next"><span class="ws-next-label">Next:</span> {esc(w["nextStep"])}</p>'
                 if w['nextStep'] else '')

    info_col = (
        '<div class="ws-info">'
        '<div class="ws-title-line">'
        f'<span class="ws-name">{esc(w["title"])}</span>'
        f'{init_tag}{cross_tag}{note_tag}{fold_badge}'
        f'<span class="ws-stage-inline stage-{stage_slug}">{esc(stage_label)}</span>'
        '</div>'
        f'{purpose_html}{next_html}'
        '</div>'
    )

    if is_off_track:
        drop_cls = ' is-dropped' if is_dropped else ''
        track_col = (
            f'<div class="parked-track{drop_cls}" role="img" aria-label="Stage: {esc(w["stage"])}">'
            f'<span class="parked-pill{drop_cls}">{esc(stage_label)}</span></div>'
        )
    else:
        track_col = _render_stage_track(w['stage'])

    ms_text = w['milestone'] or 'No milestone recorded'
    ms_date = format_date_short(w['milestoneDate'] or w['updatedAt'])
    ms_date_html = f'<time class="ws-ms-date" datetime="{esc(ms_date)}">{esc(ms_date)}</time>' if ms_date else ''
    ms_col = (
        '<div class="ws-milestone">'
        f'<span class="ws-ms-body"><span class="ws-ms-text">{esc(ms_text)}</span>'
        f'{_render_source_link(w["milestoneSource"])}</span>'
        f'{ms_date_html}'
        '</div>'
    )

    row_html = f'<div class="ws-row">{info_col}{track_col}{ms_col}</div>'

    if repo_issues:
        issue_rows = ''.join(_render_issue_row(iss) for iss in repo_issues)
        inner = (
            '<details class="ws-details">'
            f'<summary class="ws-summary">{row_html}</summary>'
            '<div class="ws-issues-band">'
            f'<ul class="issue-rows" aria-label="Issues on {esc(w["title"])}">{issue_rows}</ul>'
            '</div>'
            '</details>'
        )
    else:
        inner = row_html

    item_cls = ['ws-item']
    if is_parked:
        item_cls.append('is-parked')
    if is_dropped:
        item_cls.append('is-dropped')

    return f'<li class="{" ".join(item_cls)}" data-init-color="{esc(w["initiativeColor"])}">{inner}</li>'


def _render_issues_status(repo, now):
    """Render one short status line for the repository's tracker issue data."""
    state = repo.get('issuesState')
    read_at = repo.get('issuesReadAt')
    err = repo.get('issuesError')
    err_at = repo.get('issuesErrorAt')

    if state == 'error':
        title_parts = []
        if err:
            title_parts.append(err)
        if err_at:
            title_parts.append(f'Failed {format_exact(err_at)}')
        if read_at:
            title_parts.append(f'Last good read {format_exact(read_at)}')
        title_attr = f' title="{esc(" · ".join(title_parts))}"' if title_parts else ''
        if read_at:
            text = f'Last read failed · issues read {format_age(read_at, now)}'
        else:
            text = 'Last read failed'
        return f'<span class="foot-meta issues-state-error"{title_attr}>{esc(text)}</span>'

    if state == 'no-token':
        return '<span class="foot-meta issues-state-muted">Issues are not read: no token</span>'

    if state == 'no-tracker':
        return '<span class="foot-meta issues-state-muted">Issues are not read: no tracker setting</span>'

    if state == 'not-read':
        return '<span class="foot-meta issues-state-muted">Issues are not read yet</span>'

    if read_at:
        return (
            f'<time class="foot-meta" datetime="{esc(read_at)}" '
            f'title="Tracker read {esc(format_exact(read_at))}">'
            f'Issues read {esc(format_age(read_at, now))}</time>'
        )
    return ''


def _render_repo_card(repo, anchor_id, now):
    cls = ['repo-card']
    if repo['isFailed']:
        cls.append('update-failed')
    elif repo['isQuiet']:
        cls.append('is-quiet')

    if repo['isFailed']:
        status_pill = '<span class="repo-status-pill failed">Update failed</span>'
    elif repo['isQuiet']:
        quiet_age = format_compact_age(repo['lastSessionAt'], now) if repo['lastSessionAt'] else 'no session'
        status_pill = f'<span class="repo-status-pill quiet">Quiet · {esc(quiet_age)}</span>'
    else:
        status_pill = f'<span class="repo-status-pill active">Moved {esc(format_age(repo["lastSessionAt"], now))}</span>'

    stale_pill = (f'<span class="repo-stale-pill">{esc(plural(repo["staleCount"], "stale issue"))}</span>'
                  if repo['staleCount'] else '')
    summary_parts = [plural(len(repo['workstreams']), 'workstream'), plural(repo['issueCount'], 'issue')]
    if repo['unsortedIssues']:
        summary_parts.append(f'{len(repo["unsortedIssues"])} unsorted')

    host_chips = ''.join(f'<span class="host-chip">{esc(h)}</span>' for h in repo['hosts'])
    if repo['lastSessionAt']:
        upd_cls = 'updated-tag failed' if repo['isFailed'] else ('updated-tag stale' if repo['isQuiet'] else 'updated-tag')
        upd_html = (f'<time class="{upd_cls}" datetime="{esc(repo["lastSessionAt"])}" '
                    f'title="Last session {esc(format_exact(repo["lastSessionAt"]))}">'
                    f'Last session {esc(format_age(repo["lastSessionAt"], now))}</time>')
    else:
        upd_html = '<span class="updated-tag stale">No session recorded</span>'

    parts = [
        '<div class="card-head">'
        '<div class="card-ident">'
        f'<h3 class="card-name">{esc(repo["name"])}</h3>'
        f'{status_pill}{stale_pill}'
        f'<span class="card-counts">{esc(" · ".join(summary_parts))}</span>'
        '</div>'
        f'<div class="card-meta-top">{host_chips}{upd_html}</div>'
        '</div>'
    ]

    if repo['isFailed'] and repo['latestSession']:
        s = repo['latestSession']
        detail = f'<span class="alert-detail">{esc(s["outcome"])}</span>' if s['outcome'] else ''
        parts.append(
            '<div class="card-alert alert-danger" role="status">'
            f'<strong>Update failed {esc(format_age(s["endedAt"], now))} '
            f'({esc(format_exact(s["endedAt"]))}).</strong>'
            f'{detail}</div>'
        )
    elif repo['isQuiet'] and repo['lastSessionAt']:
        parts.append(
            '<div class="card-alert alert-stale">'
            f'<strong>No coordinator session for {esc(format_compact_age(repo["lastSessionAt"], now))}.</strong>'
            f'<span class="alert-detail">Last session {esc(format_exact(repo["lastSessionAt"]))}.</span>'
            '</div>'
        )

    active_rows = [w for w in repo['workstreams'] if w['stage'] not in ('parked', 'dropped')]
    off_rows = [w for w in repo['workstreams'] if w['stage'] in ('parked', 'dropped')]

    ws_table_parts = []
    if active_rows:
        stage_heads = ''.join(f'<span>{esc(label)}</span>' for _, label, _ in ACTIVE_STAGES)
        ws_table_parts.append(
            '<div class="ws-table-head" aria-hidden="true">'
            '<span class="ws-head-col-name">Workstream (click row for issues)</span>'
            f'<div class="ws-head-stages">{stage_heads}</div>'
            '<div class="ws-head-milestone"><span>Last milestone</span><span>Date</span></div>'
            '</div>'
            '<ul class="ws-rows">'
            + ''.join(_render_workstream_item(w, repo['name']) for w in active_rows)
            + '</ul>'
        )

    if off_rows:
        has_parked = any(w['stage'] == 'parked' for w in off_rows)
        has_dropped = any(w['stage'] == 'dropped' for w in off_rows)
        if has_parked and has_dropped:
            heading = f'Parked and dropped ({len(off_rows)})'
        elif has_dropped:
            heading = f'Dropped ({len(off_rows)})'
        else:
            heading = f'Parked ({len(off_rows)})'
        ws_table_parts.append(
            '<div class="parked-block">'
            f'<div class="parked-heading">{esc(heading)}</div>'
            '<ul class="ws-rows">'
            + ''.join(_render_workstream_item(w, repo['name']) for w in off_rows)
            + '</ul></div>'
        )

    if ws_table_parts:
        parts.append(f'<div class="ws-table">{"".join(ws_table_parts)}</div>')
    else:
        parts.append('<p class="card-empty">No workstreams recorded for this repository yet.</p>')

    if repo['unsortedIssues']:
        unsorted_stale = sum(1 for i in repo['unsortedIssues'] if i['stale'] is not None)
        stale_note = f' · {unsorted_stale} stale' if unsorted_stale else ''
        issue_rows = ''.join(_render_issue_row(iss) for iss in repo['unsortedIssues'])
        parts.append(
            '<details class="unsorted-issues-block">'
            '<summary class="unsorted-issues-head">'
            '<span class="unsorted-issues-title">'
            '<span class="fold-caret" aria-hidden="true"></span>'
            f'Unsorted issues ({len(repo["unsortedIssues"])}{esc(stale_note)})'
            '</span>'
            '<span class="unsorted-issues-note">Belong to no workstream yet</span>'
            '</summary>'
            f'<ul class="issue-rows" aria-label="Unsorted issues in {esc(repo["name"])}">{issue_rows}</ul>'
            '</details>'
        )

    issues_meta = _render_issues_status(repo, now)
    parts.append(
        '<div class="card-foot">'
        f'<p class="card-next"><span class="field-label">Next</span>{esc(repo["nextStep"])}</p>'
        f'<span class="foot-git">{issues_meta}</span>'
        '</div>'
    )

    return f'<article class="{" ".join(cls)}" id="{esc(anchor_id)}">{"".join(parts)}</article>'


def _render_repos_section(model, now):
    repos = model['repos']
    unsorted_total = sum(len(r['unsortedIssues']) for r in repos)
    note = (f'{plural(len(repos), "repository", "repositories")} · '
            f'{plural(len(model["workstreams"]), "workstream")} · '
            f'{plural(len(model["allIssues"]), "issue")} ({unsorted_total} unsorted)')
    if repos:
        cards = '\n'.join(_render_repo_card(r, model['anchors'][r['name']], now) for r in repos)
        body = f'<div class="repo-list">\n{cards}\n</div>'
    else:
        body = '<p class="empty-state">No repositories recorded yet.</p>'
    return (
        '<section id="sec-repos" aria-labelledby="repos-heading">\n'
        '<div class="section-head">\n'
        '<h2 id="repos-heading">Repositories and stage tracks</h2>\n'
        f'<span class="section-note">{esc(note)}</span>\n'
        '</div>\n'
        f'{body}\n'
        '</section>'
    )


def mark_name(server_name):
    """The name of the server in the mark of the band: its last letter has the brand color (.mark-r in travelr.css).
    The letters stay one word with no space, so a screen reader and a copy get the plain name."""
    name = '' if server_name is None else str(server_name)
    return f'{esc(name[:-1])}<span class="mark-r">{esc(name[-1:])}</span>'


def _page_frame(server_name, nav_html, theme_list_html, logout_html, band_facts_html, toc_html, main_html):
    return (
        '<!doctype html>\n'
        '<html lang="en">\n'
        '<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="text-scale" content="scale">\n'
        f'<title>Travelr - {esc(server_name)}</title>\n'
        '<script src="/static/theme.js"></script>\n'
        '<link rel="stylesheet" href="/static/theme.css">\n'
        '<link rel="stylesheet" href="/static/travelr.css">\n'
        '</head>\n'
        '<body>\n'
        '<a class="skip-link" href="#main">Skip to main content</a>\n'
        '<header class="band">\n'
        f'<a class="mark" href="/">{mark_name(server_name)}</a>\n'
        f'{nav_html}\n'
        '<h1 class="page-name">Travelr</h1>\n'
        f'<p class="facts">{band_facts_html}</p>\n'
        f'<span class="band-end">{theme_list_html}{logout_html}</span>\n'
        '</header>\n'
        f'{toc_html}'
        '<main id="main" tabindex="-1">\n'
        f'{main_html}\n'
        '</main>\n'
        '</body>\n'
        '</html>\n'
    )


def render_data(data, server_name, nav_html, theme_list_html, logout_html, now=None):
    """Render one validated schemaVersion 3 Travelr data dict into a full HTML page."""
    ref_now = now if now is not None else store_lib.now_utc()
    model = _prepare_model(data, ref_now)

    failed_sessions = sum(1 for s in model['sessions'] if s['state'] == 'update failed')
    facts = [
        f'<span>{esc(plural(len(model["initiatives"]), "initiative"))}</span>',
        f'<span>{esc(plural(len(model["repos"]), "repo"))}</span>',
        f'<span>{esc(plural(len(model["workstreams"]), "workstream"))}</span>',
        f'<span class="fact-strong">{esc(plural(len(model["allIssues"]), "issue"))}</span>',
    ]
    if model['staleIssues']:
        facts.append(f'<span class="fact-stale">{len(model["staleIssues"])} stale</span>')
    if model['generatedAt']:
        facts.append(
            f'<span title="Page data built {esc(format_exact(model["generatedAt"]))}">'
            f'Updated {esc(format_age(model["generatedAt"], ref_now))}</span>'
        )
    if failed_sessions:
        facts.append(f'<span class="fact-warn">{failed_sessions} failed</span>')

    moving_count = sum(1 for b in model['initiatives'] if b['stateWord'] != 'still')
    still_count = sum(1 for b in model['initiatives'] if b['stateWord'] == 'still')
    init_count_text = f'{len(model["initiatives"])}+1' if model['unsorted']['workstreams'] else str(len(model['initiatives']))
    stale_link_cls = 'toc-stale-link' if model['staleIssues'] else 'toc-quiet-link'
    toc_html = (
        '<nav class="toc-bar" aria-label="On this page">\n'
        '<div class="toc-links">'
        '<span class="toc-label">Jump to</span>'
        f'<a href="#sec-sessions">Recent sessions<span class="toc-count">{len(model["sessions"])}</span></a>'
        f'<a href="#sec-initiatives">Initiatives &amp; trees<span class="toc-count">{esc(init_count_text)}</span></a>'
        f'<a href="#sec-proposals">Proposed updates<span class="toc-count">{len(model["proposals"])}</span></a>'
        f'<a href="#sec-repos">Repositories<span class="toc-count">{len(model["repos"])}</span></a>'
        '</div>\n'
        '<div class="toc-cues">'
        f'<span>{moving_count} goals moving, {still_count} standing still</span>'
        f'<a href="#sec-proposals" class="{stale_link_cls}">'
        f'{esc(plural(len(model["staleIssues"]), "stale issue"))} · {esc(plural(len(model["proposals"]), "draft"))}</a>'
        '</div>\n'
        '</nav>\n'
    )

    main_html = (
        _render_sessions_section(model, ref_now)
        + '\n<div class="workspace-grid">\n'
        '<div class="workspace-main">\n'
        + _render_initiatives_section(model, ref_now)
        + '\n'
        + _render_repos_section(model, ref_now)
        + '\n</div>\n'
        + _render_side_column(model)
        + '\n</div>'
    )
    return _page_frame(server_name, nav_html, theme_list_html, logout_html, ''.join(facts), toc_html, main_html)


def render_file(path, server_name, nav_html, theme_list_html, logout_html, now=None):
    """Read `path` and render the Travelr HTML page (or a clean empty/error state inside the page frame)."""
    status, payload = load_page_data(path)
    if status == 'missing':
        body = '<p class="empty-state">No session is processed yet.</p>'
        return _page_frame(server_name, nav_html, theme_list_html, logout_html, '', '', body)
    if status == 'error':
        body = f'<p class="error-state" role="alert">{esc(payload)}</p>'
        return _page_frame(server_name, nav_html, theme_list_html, logout_html, '', '', body)
    try:
        text = render_data(payload, server_name, nav_html, theme_list_html, logout_html, now=now)
        text.encode('utf-8')
        return text
    except Exception:  # noqa: BLE001
        # The data file comes from another program. A value that the page code cannot draw (a number or a date out
        # of range, a lone surrogate) gives the error line, not a failed request.
        body = f'<p class="error-state" role="alert">{esc(f"The Travelr data file {path} holds a value that the page cannot draw.")}</p>'
        return _page_frame(server_name, nav_html, theme_list_html, logout_html, '', '', body)


# ---------------------------------------------------------------------------
# The JSON reads of /api/v1/travelr/: the parts of the page, each on demand. packages/servr/api/openapi.json names
# each answer. They read the file and the model of the page, so the app and the page show the same data.
# ---------------------------------------------------------------------------
# The fixed size of a page of sessions. The summary holds the first RECENT_SESSION_LIMIT sessions, as the page does.
SESSION_PAGE_SIZE = 50
# A cursor is base64url with no padding: _cursor makes no other character.
CURSOR_CHARS = re.compile(r'[A-Za-z0-9_-]+')
LATEST_KEYS = ('id', 'title', 'primaryRepo', 'milestone', 'milestoneDate', 'milestoneSource', 'updatedAt')


class ReadError(Exception):
    """A JSON read that answers an error: the HTTP status, the code and the message. openapi.json names each status."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def json_read(path, read, *args, now=None):
    """The answer data of one JSON read: `read(model, now, *args)` with the model of `path`. Raises ReadError: 404
    NO_DATA with no file; 503 BAD_DATA for a file that the page shows as an error line or for a value that the
    model cannot take; else the error of `read`."""
    status, payload = load_page_data(path)
    if status == 'missing':
        raise ReadError(404, 'NO_DATA', 'No session is processed yet.')
    if status == 'error':
        raise ReadError(503, 'BAD_DATA', payload)
    ref_now = now if now is not None else store_lib.now_utc()
    try:
        return read(_prepare_model(payload, ref_now), ref_now, *args)
    except ReadError:
        raise
    except Exception as error:  # noqa: BLE001 - the same guard as render_file
        raise ReadError(503, 'BAD_DATA', f'The Travelr data file {path} holds a value that the page cannot draw.') from error


def _session_order(session):
    return _sort_ts(session['endedAt']), session['sessionKey']


def _cursor(session):
    """The cursor after `session`: its sort key, so a new session at the top moves no row to the next page."""
    raw = json.dumps([session['endedAt'], session['sessionKey']]).encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _sessions_after(sessions, cursor):
    """The sessions after `cursor` in the order of the page (newest first). ReadError 400 for a cursor that no
    answer gave: a character outside CURSOR_CHARS, or a value other than a JSON list of two strings. A deep JSON
    value is a RecursionError of the decoder, also a 400: the error of the cursor, not of the data file."""
    try:
        if not CURSOR_CHARS.fullmatch(cursor):
            raise ValueError(cursor)
        mark = json.loads(base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)))
        if not (isinstance(mark, list) and len(mark) == 2 and all(isinstance(part, str) for part in mark)):
            raise TypeError(mark)
        ended, key = mark
        mark = _sort_ts(ended), key
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise ReadError(400, 'BAD_CURSOR', 'The cursor is not the next value of an answer.') from None
    return [session for session in sessions if _session_order(session) < mark]


def _page_of(sessions, size):
    items = sessions[:size]
    return items, (_cursor(items[-1]) if len(sessions) > len(items) else None)


def _initiative_head(block):
    latest = block['latestWs']
    return {
        'id': block['id'], 'name': block['name'], 'goal': block['goal'], 'color': block['color'],
        'isUnsorted': block['isUnsorted'], 'stateWord': block['stateWord'],
        'stages': [{'stage': stage, 'count': block['counts'][stage]} for stage in BAR_ORDER],
        'total': block['total'], 'activeTotal': block['activeTotal'], 'landed': block['landed'],
        'issueTotal': block['issueTotal'], 'staleTotal': block['staleTotal'], 'dimTotal': block['dimTotal'],
        'repos': block['repos'],
        'latest': None if latest is None else {key: latest[key] for key in LATEST_KEYS},
    }


def _repo_head(repo):
    return {
        'name': repo['name'], 'hosts': repo['hosts'], 'lastSessionAt': repo['lastSessionAt'],
        'isFailed': repo['isFailed'], 'isQuiet': repo['isQuiet'], 'workstreamCount': len(repo['workstreams']),
        'issueCount': repo['issueCount'], 'staleCount': repo['staleCount'],
        'unsortedIssueCount': len(repo['unsortedIssues']), 'nextStep': repo['nextStep'],
    }


def summary(model, now):
    """TravelrSummary: the counts, the initiative rows (the Unsorted block last), the repository heads and the first
    sessions."""
    sessions = model['sessions']
    first, after = _page_of(sessions, RECENT_SESSION_LIMIT)
    gen_hours = hours_since(model['generatedAt'], now)
    return {
        'generatedAt': model['generatedAt'],
        'pageStale': gen_hours is not None and gen_hours >= PAGE_STALE_HOURS,
        'staleIssueDays': model['staleIssueDays'],
        'counts': {
            'sessions': len(sessions),
            'failedSessions': sum(1 for s in sessions if s['state'] == 'update failed'),
            'initiatives': len(model['initiatives']), 'repos': len(model['repos']),
            'workstreams': len(model['workstreams']), 'issues': len(model['allIssues']),
            'staleIssues': len(model['staleIssues']), 'proposals': len(model['proposals']),
        },
        'initiatives': [_initiative_head(block) for block in [*model['initiatives'], model['unsorted']]],
        'repos': [_repo_head(repo) for repo in model['repos']],
        'sessions': first,
        'sessionsNext': after,
    }


def session_page(model, now, cursor=None):
    """TravelrSessionPage: SESSION_PAGE_SIZE sessions from the start or after `cursor`, and the cursor of the next
    page or None."""
    sessions = model['sessions'] if cursor is None else _sessions_after(model['sessions'], cursor)
    items, after = _page_of(sessions, SESSION_PAGE_SIZE)
    return {'items': items, 'next': after, 'total': len(model['sessions'])}


def repo_card(model, now, name):
    """TravelrRepoCard: one repository card, with the issues of each workstream in this repository, as the card of
    the page shows them."""
    repo = next((repo for repo in model['repos'] if repo['name'] == name), None)
    if repo is None:
        raise ReadError(404, 'NOT_FOUND', 'The Travelr data has no repository of this name.')
    return {
        'repo': _repo_head(repo),
        'latestSession': repo['latestSession'],
        'workstreams': [{**w, 'issues': [iss for iss in w['issues'] if not iss['repo'] or iss['repo'] == name]}
                        for w in repo['workstreams']],
        'unsortedIssues': repo['unsortedIssues'],
        'issuesRead': {'state': repo['issuesState'], 'readAt': repo['issuesReadAt'],
                       'error': repo['issuesError'], 'errorAt': repo['issuesErrorAt']},
    }


def initiative_tree(model, now, initiative_id):
    """TravelrInitiativeTree: the row of one initiative and its path tree (workstreams with each issue). The id
    `unsorted` names the Unsorted block."""
    blocks = [*model['initiatives'], model['unsorted']]
    block = next((block for block in blocks if block['id'] == initiative_id), None)
    if block is None:
        raise ReadError(404, 'NOT_FOUND', 'The Travelr data has no initiative of this id.')
    return {'initiative': _initiative_head(block), 'workstreams': block['workstreams']}


def stale_issues(model, now):
    """TravelrStaleIssues: the stale issue breakdown counts and the list of stale issues for the side column."""
    items = model['staleIssues']
    return {
        'staleIssueDays': model['staleIssueDays'],
        'totalIssues': len(model['allIssues']),
        'counts': {
            'merged': sum(1 for item in items if item['stale']['kind'] == 'merged'),
            'inactive': sum(1 for item in items if item['stale']['kind'] == 'inactive'),
            'drift': sum(1 for item in items if item['stale']['kind'] == 'drift'),
        },
        'items': items,
    }


def proposals(model, now):
    """TravelrProposals: the read-only proposed tracker updates for the side column."""
    return {
        'staleIssueCount': len(model['staleIssues']),
        'items': model['proposals'],
    }

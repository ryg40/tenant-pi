"""Tests for Travelr tracker issue reading, token guard, workstream linking, stale marks, and job openIssues."""
from datetime import datetime, timedelta, timezone
import http.server
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / 'packages/servr/server'
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import travelr_issues as ti  # noqa: E402
import travelr_records as tr  # noqa: E402
import travelr_runner as runner  # noqa: E402


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime('%Y-%m-%dT%H:%M:%SZ')


def _make_job(session_key, repo, ended_at, events, workstreams=None, open_issues=None, host='workstation'):
    return {
        'sessionKey': session_key,
        'repo': repo,
        'host': host,
        'endedAt': ended_at,
        'outcome': 'Completed session step',
        'events': events,
        'workstreams': workstreams or [],
        'initiatives': [
            {'id': 'local-server', 'name': 'Local server and its pages'},
        ],
        'openIssues': open_issues or [],
    }


def _make_record(session_key, outcome, workstreams, next_step='unknown', kind='work'):
    return {
        'schemaVersion': 1,
        'sessionKey': session_key,
        'kind': kind,
        'outcome': outcome,
        'workstreams': workstreams,
        'nextStep': next_step,
    }


def _ws_new(title, purpose, stage, stage_evidence, issue_links=None):
    return {
        'ref': None,
        'newTitle': title,
        'newPurpose': purpose,
        'stage': stage,
        'stageEvidence': stage_evidence,
        'milestone': None,
        'milestoneEvidence': None,
        'initiative': 'local-server',
        'issueLinks': issue_links or [],
    }


def _ws_ref(ref, stage, stage_evidence, issue_links=None):
    return {
        'ref': ref,
        'newTitle': None,
        'newPurpose': None,
        'stage': stage,
        'stageEvidence': stage_evidence,
        'milestone': None,
        'milestoneEvidence': None,
        'initiative': 'unchanged',
        'issueLinks': issue_links or [],
    }


def _tracker_item(number, title, state='open', updated_at='2026-11-28T18:00:00Z',
                  comments=1, labels=None, html_url=''):
    return {
        'number': number,
        'title': title,
        'state': state,
        'labels': [{'name': name} for name in (labels or [])],
        'updated_at': updated_at,
        'comments': comments,
        'html_url': html_url,
        'pull_request': None,
    }


def _list_fetch(pages_by_api, single_by_api=None):
    """Build an injected fetch function serving paginated open lists and optional single lookups."""
    single_by_api = single_by_api or {}

    def _fetch(url, token, allowed_api, timeout=20, allow_404=False):
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        if 'page' in query:
            page_num = int(query['page'][0])
            pages = pages_by_api.get(allowed_api, [])
            return list(pages[page_num - 1]) if 1 <= page_num <= len(pages) else []
        tail = parts.path.rsplit('/', 1)[-1]
        if tail.isdigit():
            num = int(tail)
            item = single_by_api.get(allowed_api, {}).get(num)
            if item is None and allow_404:
                return None
            if item is None:
                raise ti.TrackerReadError('HTTP 404')
            return dict(item)
        raise ti.TrackerReadError('HTTP 404')

    return _fetch


class TravelrIssuesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='travelr-issues-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.saved_env = {
            key: os.environ.get(key)
            for key in ('HOME', 'XDG_STATE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME')
        }
        self.addCleanup(self._restore_env)
        os.environ['HOME'] = str(self.base / 'home')
        os.environ['XDG_STATE_HOME'] = str(self.base / 'state')
        os.environ['XDG_CONFIG_HOME'] = str(self.base / 'config')
        os.environ['XDG_DATA_HOME'] = str(self.base / 'data')
        self.config_dir = self.base / 'config' / 'tenant-servr'
        self.config_dir.mkdir(mode=0o700, parents=True)
        self.store = self.base / 'state' / 'tenant-servr' / 'travelr'
        self.now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)

    def _restore_env(self):
        for key, value in self.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def write_config(self, travelr_obj):
        path = self.config_dir / 'config.json'
        path.write_text(json.dumps({'travelr': travelr_obj}, indent=2) + '\n', encoding='utf-8')
        os.chmod(path, 0o600)

    def write_token(self, value=None, mode=0o600, path=None):
        token = value if value is not None else secrets.token_hex(16)
        target = Path(path) if path is not None else (self.config_dir / ti.TOKEN_FILE_NAME)
        target.write_text(token + '\n', encoding='utf-8')
        os.chmod(target, mode)
        return token, target

    def test_merged_mark_requires_integration_merge_naming_the_number(self):
        api = 'https://tracker.example/api/v1/repos/org/repo-alpha'
        self.write_config({'trackers': {'repo-alpha': {'api': api}}})
        self.write_token()

        job1 = _make_job(
            'workstation:pi:m1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Work on #10, #11 and #12', 'ref': 'c111111'}],
        )
        rec1 = _make_record(
            'workstation:pi:m1', 'Started tracker workstream',
            [_ws_new('Tracker link flow', 'Link tracker entries to active workstreams', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec1, job1, store=self.store, now=self.now))

        # Integration merge names only #10 and #99 (not #11); non-integration merge names #12.
        job2 = _make_job(
            'workstation:pi:m2', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[
                {
                    'id': 'E2', 'type': 'merge', 'text': 'Merge #10 and #99 into main',
                    'integration': True, 'ref': 'a1b2c3d',
                    'href': 'https://tracker.example/org/repo-alpha/commit/a1b2c3d',
                },
                {
                    'id': 'E3', 'type': 'merge', 'text': 'Merge #12 into feature branch',
                    'integration': False, 'ref': 'f9e8d7c',
                },
            ],
            workstreams=[{'id': 'tracker-link-flow'}],
        )
        rec2 = _make_record(
            'workstation:pi:m2', 'Merged tracker branch into main',
            [_ws_ref('tracker-link-flow', 'merged', ['E2'])],
        )
        self.assertEqual([], tr.add_record(rec2, job2, store=self.store, now=self.now))

        recent = _iso(self.now - timedelta(days=1))
        fetch = _list_fetch({
            api: [[
                _tracker_item(10, 'Named by integration merge', updated_at=recent,
                              html_url='https://tracker.example/org/repo-alpha/issues/10'),
                _tracker_item(11, 'Not named by merge', updated_at=recent,
                              html_url='https://tracker.example/org/repo-alpha/issues/11'),
                _tracker_item(12, 'Named only by feature merge', updated_at=recent,
                              html_url='https://tracker.example/org/repo-alpha/issues/12'),
            ]],
        })
        cfg = runner.load_runner_config()
        results = ti.refresh_issues(cfg, store=self.store, now=self.now, force=True, fetch=fetch)
        self.assertEqual([('repo-alpha', 'ok')], results)

        data = tr.page_data(store=self.store, now=self.now)
        ws = data['workstreams'][0]
        self.assertEqual('merged', ws['stage'])
        by_num = {item['number']: item for item in ws['issues']}
        self.assertEqual({10, 11, 12}, set(by_num))

        self.assertEqual('merged', by_num[10]['stale']['kind'])
        self.assertEqual('merge', by_num[10]['stale']['evidence']['kind'])
        self.assertEqual('a1b2c3d', by_num[10]['stale']['evidence']['label'])
        self.assertEqual('https://tracker.example/org/repo-alpha/commit/a1b2c3d',
                         by_num[10]['stale']['evidence']['href'])
        self.assertIsNone(by_num[11]['stale'])
        self.assertIsNone(by_num[12]['stale'])

    def test_tracker_error_keeps_old_data_and_shows_failure_in_page_data(self):
        api = 'https://tracker.example/api/v1/repos/org/repo-alpha'
        self.write_config({'trackers': {'repo-alpha': {'api': api}}})
        self.write_token()

        job = _make_job(
            'workstation:pi:e1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Initial work on #21'}],
        )
        rec = _make_record(
            'workstation:pi:e1', 'Started error retention workstream',
            [_ws_new('Error retention check', 'Keep cached tracker entries across read failures', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        t_good = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)
        t_fail = datetime(2026, 11, 29, 11, 0, 0, tzinfo=timezone.utc)
        good_fetch = _list_fetch({
            api: [[
                _tracker_item(21, 'Keep this cached title', updated_at=_iso(t_good - timedelta(hours=2)),
                              html_url='https://tracker.example/org/repo-alpha/issues/21'),
            ]],
        })
        cfg = runner.load_runner_config()
        self.assertEqual([('repo-alpha', 'ok')],
                         ti.refresh_issues(cfg, store=self.store, now=t_good, force=True, fetch=good_fetch))

        def failing_fetch(url, token, allowed_api, timeout=20, allow_404=False):
            raise ti.TrackerReadError('HTTP 503')

        self.assertEqual([('repo-alpha', 'failed')],
                         ti.refresh_issues(cfg, store=self.store, now=t_fail, force=True, fetch=failing_fetch))

        data = tr.page_data(store=self.store, now=t_fail)
        repo_entry = data['repos'][0]
        self.assertEqual(_iso(t_good), repo_entry['issuesReadAt'])
        self.assertEqual('error', repo_entry['issuesState'])
        self.assertTrue(repo_entry['issuesError'])
        self.assertEqual(_iso(t_fail), repo_entry['issuesErrorAt'])

        ws_issues = data['workstreams'][0]['issues']
        self.assertEqual([21], [item['number'] for item in ws_issues])
        self.assertEqual('Keep this cached title', ws_issues[0]['title'])

    def test_reader_uses_only_get_and_sends_token_in_authorization_header(self):
        token, _token_path = self.write_token()
        recorded = []
        recent = _iso(self.now - timedelta(hours=3))
        server_port = [0]

        class FakeTrackerHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                auth = self.headers.get('Authorization', '')
                recorded.append({
                    'method': self.command,
                    'auth_ok': auth == f'token {token}',
                    'token_in_path': token in self.path,
                })
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                page_num = int(query.get('page', ['1'])[0])
                if page_num == 1:
                    payload = [
                        _tracker_item(
                            7, 'Loopback fetched item', updated_at=recent,
                            html_url=f'http://127.0.0.1:{server_port[0]}/org/repo-live/issues/7',
                        ),
                    ]
                else:
                    payload = []
                body = json.dumps(payload).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                recorded.append({'method': self.command, 'auth_ok': False, 'token_in_path': False})
                self.send_response(405)
                self.end_headers()

            def log_message(self, fmt, *args):
                pass

        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), FakeTrackerHandler)
        server_port[0] = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        api = f'http://127.0.0.1:{server_port[0]}/api/v1/repos/org/repo-live'
        expected_href = f'http://127.0.0.1:{server_port[0]}/org/repo-live/issues/7'
        self.write_config({'trackers': {'repo-live': {'api': api}}})

        job = _make_job(
            'workstation:pi:live1', 'repo-live', '2026-11-29T10:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Start live check for #7'}],
        )
        rec = _make_record(
            'workstation:pi:live1', 'Started loopback tracker read check',
            [_ws_new('Loopback read check', 'Verify GET and token header against loopback server', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        cfg = runner.load_runner_config()
        results = ti.refresh_issues(cfg, store=self.store, now=self.now, force=True)
        self.assertEqual([('repo-live', 'ok')], results)
        self.assertTrue(recorded)
        self.assertTrue(all(item['method'] == 'GET' for item in recorded))
        self.assertTrue(all(item['auth_ok'] for item in recorded))
        self.assertTrue(all(not item['token_in_path'] for item in recorded))

        data = tr.page_data(store=self.store, now=self.now)
        ws_issues = data['workstreams'][0]['issues']
        self.assertEqual(1, len(ws_issues))
        self.assertEqual(7, ws_issues[0]['number'])
        self.assertEqual(expected_href, ws_issues[0]['href'])

    def test_missing_token_file_requests_nothing_and_marks_issues_not_read(self):
        api = 'https://tracker.example/api/v1/repos/org/repo-notok'
        self.write_config({'trackers': {'repo-notok': {'api': api}}})

        job = _make_job(
            'workstation:pi:nt1', 'repo-notok', '2026-11-29T10:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Commit without token file'}],
        )
        rec = _make_record(
            'workstation:pi:nt1', 'Recorded session with missing token',
            [_ws_new('Missing token check', 'Verify page renders when tracker token is absent', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        calls = []

        def should_not_run(url, token, allowed_api, timeout=20, allow_404=False):
            calls.append(url)
            raise AssertionError('fetch must not run without a token file')

        cfg = runner.load_runner_config()
        results = ti.refresh_issues(cfg, store=self.store, now=self.now, force=True, fetch=should_not_run)
        self.assertEqual([('repo-notok', 'no token')], results)
        self.assertEqual([], calls)

        data = tr.page_data(store=self.store, now=self.now)
        repo_entry = data['repos'][0]
        self.assertIsNone(repo_entry['issuesReadAt'])
        self.assertEqual('no-token', repo_entry['issuesState'])

    def test_group_or_world_readable_token_file_is_refused(self):
        api = 'https://tracker.example/api/v1/repos/org/repo-perm'
        self.write_config({'trackers': {'repo-perm': {'api': api}}})
        job = _make_job(
            'workstation:pi:perm1', 'repo-perm', '2026-11-29T10:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Check token mode refusal'}],
        )
        rec = _make_record(
            'workstation:pi:perm1', 'Recorded session for token mode check',
            [_ws_new('Token mode guard', 'Refuse group or world readable tracker token files', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        token, token_path = self.write_token(mode=0o644)
        calls = []

        def should_not_run(url, tok, allowed_api, timeout=20, allow_404=False):
            calls.append(url)
            return []

        cfg = runner.load_runner_config()
        for bad_mode in (0o640, 0o604, 0o644):
            os.chmod(token_path, bad_mode)
            with self.assertRaises(ti.TokenFileError) as ctx:
                ti.read_token_file(token_path)
            self.assertIn(str(token_path), str(ctx.exception))
            self.assertNotIn(token, str(ctx.exception))
            with self.assertRaises(ti.TokenFileError):
                ti.refresh_issues(cfg, store=self.store, now=self.now, force=True, fetch=should_not_run)
        self.assertEqual([], calls)

        os.chmod(token_path, 0o600)
        self.assertEqual(token, ti.read_token_file(token_path))

    def test_proposed_link_makes_no_stale_mark(self):
        api = 'https://tracker.example/api/v1/repos/org/repo-prop'
        self.write_config({'trackers': {'repo-prop': {'api': api}}})
        self.write_token()

        # Integration merge does NOT name #31; model proposes linking #31 with that merge event.
        job = _make_job(
            'workstation:pi:p1', 'repo-prop', '2026-11-29T10:00:00Z',
            events=[{
                'id': 'E1', 'type': 'merge', 'text': 'Merged topic/update into main',
                'integration': True, 'ref': 'b4c5d6e',
            }],
            open_issues=[{'number': 31, 'title': 'Proposed tracker item'}],
        )
        rec = _make_record(
            'workstation:pi:p1', 'Merged branch and proposed link',
            [_ws_new(
                'Proposed link workstream',
                'Check that a proposed link never creates a stale mark',
                'merged', ['E1'],
                issue_links=[{'number': 31, 'evidence': 'E1'}],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        recent = _iso(self.now - timedelta(days=1))
        fetch = _list_fetch({
            api: [[
                _tracker_item(31, 'Proposed tracker item', updated_at=recent,
                              html_url='https://tracker.example/org/repo-prop/issues/31'),
            ]],
        })
        cfg = runner.load_runner_config()
        self.assertEqual([('repo-prop', 'ok')],
                         ti.refresh_issues(cfg, store=self.store, now=self.now, force=True, fetch=fetch))

        data = tr.page_data(store=self.store, now=self.now)
        ws_issues = data['workstreams'][0]['issues']
        self.assertEqual(1, len(ws_issues))
        self.assertEqual(31, ws_issues[0]['number'])
        self.assertEqual('proposed', ws_issues[0]['linkKind'])
        self.assertIsNone(ws_issues[0]['stale'])
        self.assertEqual([], data['repos'][0]['unsortedIssues'])

    def test_build_full_job_open_issues_only_unlinked_open_max_40(self):
        api_a = 'https://tracker.example/api/v1/repos/org/repo-a'
        api_b = 'https://tracker.example/api/v1/repos/org/repo-b'
        self.write_config({'trackers': {'repo-a': {'api': api_a}, 'repo-b': {'api': api_b}}})
        self.write_token()

        # Link #44 and #45 in repo-a to a workstream; also seed repo-b as a processed repo.
        job_a = _make_job(
            'workstation:pi:ja1', 'repo-a', '2026-11-29T09:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Linked #44 and #45 to workstream'}],
        )
        rec_a = _make_record(
            'workstation:pi:ja1', 'Linked two issues in repo-a',
            [_ws_new('Repo alpha thread', 'Hold linked open issues outside openIssues input', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec_a, job_a, store=self.store, now=self.now))

        job_b = _make_job(
            'workstation:pi:jb1', 'repo-b', '2026-11-29T09:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Unrelated repo-b commit'}],
        )
        rec_b = _make_record(
            'workstation:pi:jb1', 'Added repo-b session record',
            [_ws_new('Repo beta thread', 'Keep other repository issues separate from repo-a', 'in progress', ['E1'])],
        )
        self.assertEqual([], tr.add_record(rec_b, job_b, store=self.store, now=self.now))

        base_dt = datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc)
        open_items_a = [
            _tracker_item(
                num, f'Open item {num}', state='open',
                updated_at=_iso(base_dt + timedelta(hours=num)),
                html_url=f'https://tracker.example/org/repo-a/issues/{num}',
            )
            for num in range(1, 46)
        ]
        closed_items_a = [
            _tracker_item(
                num, f'Closed item {num}', state='closed',
                updated_at=_iso(base_dt + timedelta(hours=num)),
                html_url=f'https://tracker.example/org/repo-a/issues/{num}',
            )
            for num in (101, 102)
        ]
        open_items_b = [
            _tracker_item(
                500, 'Other repo open item', state='open',
                updated_at=_iso(self.now - timedelta(minutes=5)),
                html_url='https://tracker.example/org/repo-b/issues/500',
            ),
        ]

        fetch = _list_fetch({
            api_a: [open_items_a + closed_items_a],
            api_b: [open_items_b],
        })
        cfg = runner.load_runner_config()
        ti.refresh_issues(cfg, store=self.store, now=self.now, force=True, fetch=fetch)

        session_job = {
            'schemaVersion': 1,
            'sessionKey': 'workstation:pi:next-a',
            'repo': 'repo-a',
            'host': 'workstation',
            'endedAt': _iso(self.now),
            'outcome': None,
            'events': [{'id': 'E1', 'type': 'owner', 'text': 'Check next steps.'}],
            'harness': 'pi',
            'createdAt': _iso(self.now),
        }
        full_job = runner.build_full_job(session_job, store=self.store, now=self.now)
        open_issues = full_job['openIssues']

        self.assertEqual(40, len(open_issues))
        self.assertEqual([{'number': num, 'title': f'Open item {num}'} for num in range(43, 3, -1)], open_issues)

    def test_redirect_is_refused_without_following(self):
        token = secrets.token_hex(16)
        hits = []

        class RedirectHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(302)
                self.send_header('Location', '/redirected-target')
                self.end_headers()

            def log_message(self, fmt, *args):
                pass

        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), RedirectHandler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        api = f'http://127.0.0.1:{port}/api/v1/repos/org/repo-redir'
        with self.assertRaises(ti.TrackerReadError) as ctx:
            ti.http_get_json(f'{api}/issues?state=open&type=issues&limit=50&page=1', token, api)
        self.assertNotIn(token, str(ctx.exception))
        self.assertNotIn('/redirected-target', hits)


if __name__ == '__main__':
    unittest.main()

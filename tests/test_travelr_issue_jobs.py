"""Tests for Travelr issue drift checks, read-only stale-issue drafts, cache, limits, and bodyExcerpt."""
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import secrets
import shlex
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / 'packages/servr/server'
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import travelr_issue_jobs as ij  # noqa: E402
import travelr_issues as ti  # noqa: E402
import travelr_records as tr  # noqa: E402
import travelr_runner as runner  # noqa: E402


FAKE_ISSUE_MODEL_SCRIPT = """import json
import os
from pathlib import Path
import sys

state_dir = Path(os.environ['FAKE_MODEL_DIR'])
rules_path = state_dir / 'rules.json'
prompts_path = state_dir / 'prompts.json'
count_path = state_dir / 'calls.txt'

prompt = sys.stdin.read()
prompts = json.loads(prompts_path.read_text(encoding='utf-8')) if prompts_path.exists() else []
prompts.append(prompt)
prompts_path.write_text(json.dumps(prompts), encoding='utf-8')
count_path.write_text(str(len(prompts)), encoding='utf-8')

cfg = json.loads(rules_path.read_text(encoding='utf-8'))
if cfg.get('failExit'):
    sys.exit(int(cfg['failExit']))

marker = '\\nINPUT:\\n'
input_obj = {}
if marker in prompt:
    after = prompt.split(marker, 1)[1]
    line = after.splitlines()[0]
    input_obj = json.loads(line)

title = input_obj.get('issueTitle', '')
is_draft = 'kind' in input_obj
table = cfg.get('drafts', {}) if is_draft else cfg.get('drifts', {})
answer = table.get(title)
if answer is None:
    answer = cfg.get('defaultDraft' if is_draft else 'defaultDrift', '{}')
if not isinstance(answer, str):
    answer = json.dumps(answer)
sys.stdout.write(answer)
sys.stdout.flush()
"""


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime('%Y-%m-%dT%H:%M:%SZ')


def _make_job(session_key, repo, ended_at, events, workstreams=None, host='workstation'):
    return {
        'sessionKey': session_key,
        'repo': repo,
        'host': host,
        'endedAt': ended_at,
        'outcome': 'Completed session step',
        'events': events,
        'workstreams': workstreams or [],
        'initiatives': [{'id': 'local-server', 'name': 'Local server and its pages'}],
        'openIssues': [],
    }


def _make_record(session_key, outcome, workstreams, next_step='unknown'):
    return {
        'schemaVersion': 1,
        'sessionKey': session_key,
        'kind': 'work',
        'outcome': outcome,
        'workstreams': workstreams,
        'nextStep': next_step,
    }


def _ws_new(title, purpose, stage, stage_evidence, milestone=None, milestone_evidence=None):
    return {
        'ref': None,
        'newTitle': title,
        'newPurpose': purpose,
        'stage': stage,
        'stageEvidence': stage_evidence,
        'milestone': milestone,
        'milestoneEvidence': milestone_evidence,
        'initiative': 'local-server',
        'issueLinks': [],
    }


def _tracker_item(number, title, body='', state='open', updated_at='2026-11-26T12:00:00Z',
                  comments=0, labels=None, html_url=''):
    return {
        'number': number,
        'title': title,
        'body': body,
        'state': state,
        'labels': [{'name': name} for name in (labels or [])],
        'updated_at': updated_at,
        'comments': comments,
        'html_url': html_url,
        'pull_request': None,
    }


def _list_fetch(pages_by_api, by_number=None):
    def _fetch(url, token, allowed_api, timeout=20, allow_404=False):
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        if 'page' in query:
            page_num = int(query['page'][0])
            pages = pages_by_api.get(allowed_api, [])
            return list(pages[page_num - 1]) if 1 <= page_num <= len(pages) else []
        if by_number is not None:
            tail = parts.path.rsplit('/', 1)[-1]
            if tail.isdigit() and int(tail) in by_number:
                return dict(by_number[int(tail)])
        if allow_404:
            return None
        raise ti.TrackerReadError('HTTP 404')

    return _fetch


class TravelrIssueJobsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='travelr-issue-jobs-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.saved_env = {
            key: os.environ.get(key)
            for key in ('HOME', 'XDG_STATE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                        'FAKE_MODEL_DIR', 'SERVR_TRAVELR_MODEL_COMMAND')
        }
        self.addCleanup(self._restore_env)

        os.environ['HOME'] = str(self.base / 'home')
        os.environ['XDG_STATE_HOME'] = str(self.base / 'state')
        os.environ['XDG_CONFIG_HOME'] = str(self.base / 'config')
        os.environ['XDG_DATA_HOME'] = str(self.base / 'data')

        self.config_dir = self.base / 'config' / 'tenant-servr'
        self.config_dir.mkdir(mode=0o700, parents=True)
        self.store = self.base / 'state' / 'tenant-servr' / 'travelr'

        self.model_dir = self.base / 'model'
        self.model_dir.mkdir(mode=0o700)
        self.fake_model = self.model_dir / 'fake_issue_model.py'
        self.fake_model.write_text(FAKE_ISSUE_MODEL_SCRIPT, encoding='utf-8')
        os.environ['FAKE_MODEL_DIR'] = str(self.model_dir)
        os.environ['SERVR_TRAVELR_MODEL_COMMAND'] = ' '.join(
            shlex.quote(part) for part in (sys.executable, '-B', str(self.fake_model))
        )

        self.now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)
        self.api = 'https://tracker.example/api/v1/repos/org/repo-alpha'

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

    def write_token(self):
        target = self.config_dir / ti.TOKEN_FILE_NAME
        target.write_text(secrets.token_hex(16) + '\n', encoding='utf-8')
        os.chmod(target, 0o600)

    def set_model_rules(self, rules):
        (self.model_dir / 'rules.json').write_text(json.dumps(rules), encoding='utf-8')

    def call_count(self):
        path = self.model_dir / 'calls.txt'
        return int(path.read_text(encoding='utf-8').strip()) if path.exists() else 0

    def recorded_prompts(self):
        path = self.model_dir / 'prompts.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []

    def seed_issues(self, items, extra_config=None, by_number=None):
        cfg_obj = {'trackers': {'repo-alpha': {'api': self.api}}, 'issueRefreshMinutes': 1440}
        if extra_config:
            cfg_obj.update(extra_config)
        self.write_config(cfg_obj)
        self.write_token()
        cfg = runner.load_runner_config()
        results = ti.refresh_issues(
            cfg, store=self.store, now=self.now, force=True,
            fetch=_list_fetch({self.api: [items]}, by_number=by_number),
        )
        self.assertEqual([('repo-alpha', 'ok')], results)

    def _seed_merged_workstream(self, session_suffix, numbers):
        refs = ', '.join(f'#{num}' for num in numbers)
        session_key = f'workstation:pi:{session_suffix}'
        job = _make_job(
            session_key, 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{
                'id': 'E1', 'type': 'merge', 'text': f'Merged {refs} into main',
                'integration': True, 'ref': f'm-{session_suffix}',
            }],
        )
        rec = _make_record(
            session_key, 'Merged tracked items into main',
            [_ws_new(
                f'Merge flow {session_suffix}',
                'Keep merged issue drafts current and within limits',
                'merged', ['E1'],
                milestone='Merged tracked items into main',
                milestone_evidence=['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

    def test_drift_answer_bad_false_and_true_marks(self):
        job = _make_job(
            'workstation:pi:drift-1', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Worked on #11, #12 and #13', 'ref': 'a1b2c3d'}],
        )
        rec = _make_record(
            'workstation:pi:drift-1', 'Moved overview layout to branch trees',
            [_ws_new(
                'Overview layout work',
                'Build the overview page with wide initiative rows and path trees',
                'in progress', ['E1'],
                milestone='Switched layout to wide initiative path trees',
                milestone_evidence=['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        older = _iso(self.now - timedelta(days=3))
        self.seed_issues(
            [
                _tracker_item(11, 'Bad drift item', body='Original scope A', updated_at=older),
                _tracker_item(12, 'Fitting scope item', body='Build wide initiative path trees', updated_at=older),
                _tracker_item(13, 'Drifted scope item', body='Keep compact card tiles only', updated_at=older),
            ],
            extra_config={'issueJobCallsPerRun': 10},
        )
        self.set_model_rules({
            'drifts': {
                'Bad drift item': {'drifted': 'yes', 'detail': 'String boolean breaks the schema rule'},
                'Fitting scope item': {'drifted': False, 'detail': 'Scope still fits the recent path tree milestone.'},
                'Drifted scope item': {'drifted': True, 'detail': 'Text asks for compact tiles after path tree switch.'},
            },
            'drafts': {
                'Drifted scope item': {'draft': 'Updated scope: work moved from compact tiles to wide initiative path trees.'},
            },
        })

        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))

        page = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        by_num = {iss['number']: iss for iss in page['workstreams'][0]['issues']}
        self.assertIsNone(by_num[11]['stale'])
        self.assertIsNone(by_num[12]['stale'])
        self.assertIsNotNone(by_num[13]['stale'])
        self.assertEqual('drift', by_num[13]['stale']['kind'])
        self.assertEqual('Text asks for compact tiles after path tree switch.', by_num[13]['stale']['detail'])

        proposals = page['proposedUpdates']
        self.assertEqual([13], [p['issueNumber'] for p in proposals])
        self.assertEqual('new text', proposals[0]['kind'])

    def test_draft_over_40_words_is_rejected(self):
        job = _make_job(
            'workstation:pi:long-1', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{
                'id': 'E1', 'type': 'merge', 'text': 'Merged #21 into main',
                'integration': True, 'ref': 'merge-21',
            }],
        )
        rec = _make_record(
            'workstation:pi:long-1', 'Merged branch for item twenty one',
            [_ws_new(
                'Merge cleanup flow',
                'Close merged tracker entries with verified evidence',
                'merged', ['E1'],
                milestone='Merged branch for tracked cleanup work',
                milestone_evidence=['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        recent = _iso(self.now - timedelta(days=1))
        self.seed_issues([
            _tracker_item(21, 'Merged item with long draft', body='Clean up old handler', updated_at=recent),
        ])
        too_long = ' '.join(f'word{i}' for i in range(1, 46))
        self.set_model_rules({
            'drafts': {
                'Merged item with long draft': {'draft': too_long},
            },
        })

        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))

        page = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual('merged', page['workstreams'][0]['issues'][0]['stale']['kind'])
        self.assertEqual([], page['proposedUpdates'])

    def test_second_run_with_no_change_makes_no_model_call(self):
        job = _make_job(
            'workstation:pi:cache-1', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[
                {'id': 'E1', 'type': 'commit', 'text': 'Updated #31 and #32', 'ref': 'c112233'},
                {'id': 'E2', 'type': 'merge', 'text': 'Merged #31 into main', 'integration': True, 'ref': 'm112233'},
            ],
        )
        rec = _make_record(
            'workstation:pi:cache-1', 'Landed cache check milestone',
            [_ws_new(
                'Cache stability thread',
                'Verify repeated runs reuse cached issue answers',
                'merged', ['E2'],
                milestone='Switched work to cached summary flow',
                milestone_evidence=['E2'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        older = _iso(self.now - timedelta(days=2))
        self.seed_issues([
            _tracker_item(31, 'Cached merged item', body='Merge work', updated_at=older),
            _tracker_item(32, 'Cached drift item', body='Old uncached design', updated_at=older),
        ])
        self.set_model_rules({
            'drifts': {
                'Cached drift item': {'drifted': True, 'detail': 'Design moved to cached summary flow.'},
            },
            'drafts': {
                'Cached merged item': {'draft': 'Work merged in m112233; this item can close.'},
                'Cached drift item': {'draft': 'Updated scope: work now uses the cached summary flow.'},
            },
        })

        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        calls_first = self.call_count()
        self.assertGreater(calls_first, 0)

        page = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual({31, 32}, {p['issueNumber'] for p in page['proposedUpdates']})

        # Second run with no change makes zero model calls.
        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        self.assertEqual(calls_first, self.call_count())

    def test_calls_per_run_limit_and_zero_turns_jobs_off(self):
        job = _make_job(
            'workstation:pi:limit-1', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{
                'id': 'E1', 'type': 'merge', 'text': 'Merged #41, #42, #43 and #44 into main',
                'integration': True, 'ref': 'm444444',
            }],
        )
        rec = _make_record(
            'workstation:pi:limit-1', 'Merged four tracked items',
            [_ws_new(
                'Call cap check',
                'Respect per-run model call budget for issue jobs',
                'merged', ['E1'],
                milestone='Merged four tracked items into main',
                milestone_evidence=['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        items = [
            _tracker_item(
                40 + idx, f'Capped item {idx}', body=f'Body {idx}',
                updated_at=_iso(self.now - timedelta(hours=idx)),
            )
            for idx in range(1, 5)
        ]
        self.set_model_rules({
            'defaultDraft': {'draft': 'Work merged in m444444; this item can close.'},
        })

        # Value 0 turns both jobs off.
        self.seed_issues(items, extra_config={'issueJobCallsPerRun': 0})
        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        self.assertEqual(0, self.call_count())
        page0 = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual([], page0['proposedUpdates'])

        # Limit of 2 stops the calls of one run at 2.
        self.write_config({
            'trackers': {'repo-alpha': {'api': self.api}},
            'issueRefreshMinutes': 1440,
            'issueJobCallsPerRun': 2,
        })
        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        self.assertEqual(2, self.call_count())
        page2 = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual(2, len(page2['proposedUpdates']))

    def test_body_excerpt_cut_at_1200_and_absent_from_page_and_full_job(self):
        job = _make_job(
            'workstation:pi:body-1', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Commit for #51', 'ref': 'b515151'}],
        )
        rec = _make_record(
            'workstation:pi:body-1', 'Recorded session for body excerpt check',
            [_ws_new(
                'Body excerpt guard',
                'Keep bounded body excerpts out of page and session jobs',
                'in progress', ['E1'],
                milestone='Landed body excerpt storage guard',
                milestone_evidence=['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))

        head_marker = 'EXCERPT-HEAD-MARKER-71'
        tail_marker = 'EXCERPT-TAIL-MARKER-99'
        long_body = f'{head_marker}\n\x07' + ('a' * 1300) + f' {tail_marker}'
        older = _iso(self.now - timedelta(days=2))
        self.seed_issues([
            _tracker_item(51, 'Linked long body item', body=long_body, updated_at=older),
            _tracker_item(52, 'Unlinked long body item', body=long_body, updated_at=older),
        ])
        self.set_model_rules({
            'defaultDrift': {'drifted': False, 'detail': 'Body still matches the current guard milestone.'},
        })

        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))

        # Stored bodyExcerpt is cut at 1,200 chars, one line, no control chars, and no tail marker.
        stored_issues = json.loads((self.store / 'issues.json').read_text(encoding='utf-8'))['repos']['repo-alpha']['issues']
        by_num = {item['number']: item for item in stored_issues}
        excerpt = by_num[51]['bodyExcerpt']
        self.assertEqual(1200, len(excerpt))
        self.assertIn(head_marker, excerpt)
        self.assertNotIn(tail_marker, excerpt)
        self.assertNotIn('\n', excerpt)
        self.assertNotIn('\x07', excerpt)

        # Model prompt saw the bounded excerpt, never the tail marker.
        prompts = self.recorded_prompts()
        self.assertTrue(prompts)
        self.assertIn(head_marker, prompts[0])
        self.assertNotIn(tail_marker, prompts[0])

        # Neither bodyExcerpt nor its text appears in page.json or build_full_job.
        page_raw = (self.store / 'page.json').read_text(encoding='utf-8')
        self.assertNotIn('bodyExcerpt', page_raw)
        self.assertNotIn(head_marker, page_raw)

        session_job = {
            'schemaVersion': 1,
            'sessionKey': 'workstation:pi:body-next',
            'repo': 'repo-alpha',
            'host': 'workstation',
            'endedAt': _iso(self.now),
            'outcome': None,
            'events': [{'id': 'E1', 'type': 'owner', 'text': 'Check unlinked items.'}],
            'harness': 'pi',
            'createdAt': _iso(self.now),
        }
        full_job = runner.build_full_job(session_job, store=self.store, now=self.now)
        self.assertEqual([{'number': 52, 'title': 'Unlinked long body item'}], full_job['openIssues'])
        full_job_raw = json.dumps(full_job)
        self.assertNotIn('bodyExcerpt', full_job_raw)
        self.assertNotIn(head_marker, full_job_raw)

    def test_failed_model_call_in_issue_jobs_exits_zero_and_keeps_records(self):
        job = _make_job(
            'workstation:pi:fail-1', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{
                'id': 'E1', 'type': 'merge', 'text': 'Merged #61 into main',
                'integration': True, 'ref': 'm616161',
            }],
        )
        rec = _make_record(
            'workstation:pi:fail-1', 'Merged tracked work before model failure',
            [_ws_new(
                'Failure isolation check',
                'Ensure issue job model errors never break the runner',
                'merged', ['E1'],
                milestone='Merged work before simulated model failure',
                milestone_evidence=['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job, store=self.store, now=self.now))
        records_before = (self.store / 'records.jsonl').read_bytes()

        self.seed_issues([
            _tracker_item(61, 'Item during model outage', body='Body text', updated_at=_iso(self.now - timedelta(days=1))),
        ])
        self.set_model_rules({'failExit': 1})

        code = runner.run_queue(store=self.store, now=self.now, out=io.StringIO())
        self.assertEqual(0, code)
        self.assertEqual(records_before, (self.store / 'records.jsonl').read_bytes())
        page = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual([], page['proposedUpdates'])

    def test_daily_call_limit_holds_across_runs_and_clock_moving_back(self):
        self._seed_merged_workstream('daily', [71, 72, 73, 74, 75])
        items = [
            _tracker_item(
                70 + idx, f'Daily item {idx}', body=f'Body {idx}',
                updated_at=_iso(self.now - timedelta(hours=idx)),
            )
            for idx in range(1, 6)
        ]
        self.seed_issues(items, extra_config={'issueJobCallsPerRun': 1, 'issueJobCallsPerDay': 3})
        self.set_model_rules({'defaultDraft': {'draft': 'Work merged in m-daily; this item can close.'}})

        steps = (
            (datetime(2026, 11, 29, 0, 1, 0, tzinfo=timezone.utc), 1),
            (datetime(2026, 11, 28, 23, 59, 0, tzinfo=timezone.utc), 2),
            (datetime(2026, 11, 29, 0, 2, 0, tzinfo=timezone.utc), 3),
            (datetime(2026, 11, 29, 0, 3, 0, tzinfo=timezone.utc), 3),
            (datetime(2026, 11, 28, 23, 58, 0, tzinfo=timezone.utc), 3),
            (datetime(2026, 11, 29, 0, 4, 0, tzinfo=timezone.utc), 3),
        )
        for when, expected_calls in steps:
            self.assertEqual(0, runner.run_queue(store=self.store, now=when, out=io.StringIO()))
            self.assertEqual(expected_calls, self.call_count())

    def test_failed_key_skipped_within_24_hours(self):
        self._seed_merged_workstream('cool', [81])
        self.seed_issues([
            _tracker_item(81, 'Failed once item', body='Body 81', updated_at=_iso(self.now - timedelta(hours=1))),
        ])
        self.set_model_rules({'failExit': 1})
        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        self.assertEqual(1, self.call_count())

        # Within 24 hours the failed key is skipped even after the model recovers.
        self.set_model_rules({'defaultDraft': {'draft': 'Work merged in m-cool; this item can close.'}})
        self.assertEqual(0, runner.run_queue(
            store=self.store, now=self.now + timedelta(hours=12), out=io.StringIO(),
        ))
        self.assertEqual(1, self.call_count())

    def test_retry_counts_against_calls_per_run_limit(self):
        self._seed_merged_workstream('retry', [82])
        self.seed_issues(
            [_tracker_item(82, 'Bad first answer item', body='Body 82', updated_at=_iso(self.now - timedelta(hours=1)))],
            extra_config={'issueJobCallsPerRun': 1},
        )
        self.set_model_rules({'defaultDraft': {'draft': ''}})

        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        self.assertEqual(1, self.call_count())

    def test_shown_draft_disappears_on_close_title_or_body_change(self):
        self._seed_merged_workstream('stale', [91, 92, 93, 94])
        updated = _iso(self.now - timedelta(hours=1))
        self.seed_issues([
            _tracker_item(91, 'Closing item', body='Body 91', updated_at=updated),
            _tracker_item(92, 'Retitled item', body='Body 92', updated_at=updated),
            _tracker_item(93, 'Edited body item', body='Body 93 original', updated_at=updated),
            _tracker_item(94, 'Unchanged item', body='Body 94', updated_at=updated),
        ])
        self.set_model_rules({'defaultDraft': {'draft': 'Work merged in m-stale; this item can close.'}})

        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        page_before = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual({91, 92, 93, 94}, {p['issueNumber'] for p in page_before['proposedUpdates']})
        calls_before = self.call_count()

        # Close #91, rename #92, edit #93 body; keep #94 unchanged with issue jobs off.
        self.seed_issues(
            [
                _tracker_item(92, 'Retitled item v2', body='Body 92', updated_at=updated),
                _tracker_item(93, 'Edited body item', body='Body 93 changed', updated_at=updated),
                _tracker_item(94, 'Unchanged item', body='Body 94', updated_at=updated),
            ],
            extra_config={'issueJobCallsPerRun': 0},
            by_number={91: _tracker_item(91, 'Closing item', body='Body 91', state='closed', updated_at=updated)},
        )
        self.assertEqual(0, runner.run_queue(store=self.store, now=self.now, out=io.StringIO()))
        self.assertEqual(calls_before, self.call_count())
        page_after = json.loads((self.store / 'page.json').read_text(encoding='utf-8'))
        by_num = {iss['number']: iss for iss in page_after['workstreams'][0]['issues']}
        self.assertEqual('closed', by_num[91]['state'])
        self.assertEqual([94], [p['issueNumber'] for p in page_after['proposedUpdates']])


if __name__ == '__main__':
    unittest.main()

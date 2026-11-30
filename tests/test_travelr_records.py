"""Tests for the Travelr record store, record check and page-data fold (packages/servr/server/travelr_records.py)."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / 'packages/servr/server'
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import travelr_records as tr  # noqa: E402


def make_job(session_key, repo, ended_at, events, workstreams=None, host='workstation'):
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
            {'id': 'herdr-workflow', 'name': 'Herdr coordinator workflow'},
        ],
        'openIssues': [],
    }


def make_record(session_key, outcome, workstreams, next_step='unknown', kind='work'):
    return {
        'schemaVersion': 1,
        'sessionKey': session_key,
        'kind': kind,
        'outcome': outcome,
        'workstreams': workstreams,
        'nextStep': next_step,
    }


def new_workstream_entry(title, purpose, stage, stage_evidence, initiative='local-server',
                         milestone=None, milestone_evidence=None):
    return {
        'ref': None,
        'newTitle': title,
        'newPurpose': purpose,
        'stage': stage,
        'stageEvidence': stage_evidence,
        'milestone': milestone,
        'milestoneEvidence': milestone_evidence,
        'initiative': initiative,
        'issueLinks': [],
    }


def ref_workstream_entry(ref, stage, stage_evidence, initiative='unchanged',
                         milestone=None, milestone_evidence=None):
    return {
        'ref': ref,
        'newTitle': None,
        'newPurpose': None,
        'stage': stage,
        'stageEvidence': stage_evidence,
        'milestone': milestone,
        'milestoneEvidence': milestone_evidence,
        'initiative': initiative,
        'issueLinks': [],
    }


class TravelrRecordsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='travelr-records-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.saved_env = {key: os.environ.get(key) for key in ('HOME', 'XDG_STATE_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME')}
        self.addCleanup(self._restore_env)
        os.environ['HOME'] = str(self.base / 'home')
        os.environ['XDG_STATE_HOME'] = str(self.base / 'state')
        os.environ['XDG_CONFIG_HOME'] = str(self.base / 'config')
        os.environ['XDG_DATA_HOME'] = str(self.base / 'data')
        self.store = self.base / 'state' / 'tenant-servr' / 'travelr'

    def _restore_env(self):
        for key, value in self.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_rejected_record_leaves_store_and_page_unchanged(self):
        job1 = make_job(
            'workstation:pi:s1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Initial module commit'}],
        )
        rec1 = make_record(
            'workstation:pi:s1', 'Started Travelr record store module',
            [new_workstream_entry(
                'Travelr record store',
                'Store session records and fold them into page data',
                'in progress', ['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec1, job1))
        page_path = tr.write_page()

        records_before = (self.store / 'records.jsonl').read_bytes()
        page_before = page_path.read_bytes()

        job2 = make_job(
            'workstation:pi:s2', 'repo-alpha', '2026-11-28T19:00:00Z',
            events=[{'id': 'E2', 'type': 'report', 'text': 'Reported progress'}],
            workstreams=[{'id': 'travelr-record-store'}],
        )
        bad_rec = make_record(
            'workstation:pi:s2', 'Claimed missing evidence id',
            [ref_workstream_entry('travelr-record-store', 'in progress', ['E999'])],
        )
        rules = tr.add_record(bad_rec, job2)
        self.assertTrue(rules)
        self.assertEqual(records_before, (self.store / 'records.jsonl').read_bytes())
        self.assertEqual(page_before, page_path.read_bytes())

    def test_stage_guard_requires_integration_merge_for_merged(self):
        job1 = make_job(
            'workstation:pi:s1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Commit on feature branch'}],
        )
        rec1 = make_record(
            'workstation:pi:s1', 'Started feature workstream',
            [new_workstream_entry(
                'Server route update',
                'Update server routes to match the final layout',
                'in progress', ['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec1, job1))

        # Claim merged with only a report event: stage stays 'in progress' and note is set.
        job2 = make_job(
            'workstation:pi:s2', 'repo-alpha', '2026-11-28T19:00:00Z',
            events=[{'id': 'E2', 'type': 'report', 'text': 'Summary claims merge finished'}],
            workstreams=[{'id': 'server-route-update'}],
        )
        rec2 = make_record(
            'workstation:pi:s2', 'Claimed merge without merge event',
            [ref_workstream_entry('server-route-update', 'merged', ['E2'])],
        )
        self.assertEqual([], tr.add_record(rec2, job2))
        ws_after_report = tr.page_data()['workstreams'][0]
        self.assertEqual('in progress', ws_after_report['stage'])
        self.assertEqual('stage claim not proven', ws_after_report['stageNote'])

        # Claim merged with an integration merge event: stage advances and note clears.
        job3 = make_job(
            'workstation:pi:s3', 'repo-alpha', '2026-11-28T20:00:00Z',
            events=[{
                'id': 'E3', 'type': 'merge', 'text': 'Merged topic/routes into main',
                'integration': True, 'ref': 'merge !12', 'href': '#merge-12',
            }],
            workstreams=[{'id': 'server-route-update'}],
        )
        rec3 = make_record(
            'workstation:pi:s3', 'Merged route update into main',
            [ref_workstream_entry('server-route-update', 'merged', ['E3'])],
        )
        self.assertEqual([], tr.add_record(rec3, job3))
        ws_after_merge = tr.page_data()['workstreams'][0]
        self.assertEqual('merged', ws_after_merge['stage'])
        self.assertIsNone(ws_after_merge['stageNote'])

    def test_string_with_http_or_angle_bracket_is_rejected(self):
        job = make_job(
            'workstation:pi:s1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'report', 'text': 'Checked status'}],
        )
        http_rec = make_record('workstation:pi:s1', 'Checked http reference link', [], kind='no-change')
        angle_rec = make_record('workstation:pi:s1', 'Checked <tag> markup text', [], kind='no-change')
        self.assertTrue(tr.check_record(http_rec, job))
        self.assertTrue(tr.check_record(angle_rec, job))

    def test_cross_repository_record_adds_repo_to_existing_workstream(self):
        job1 = make_job(
            'workstation:pi:s1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'Server side commit'}],
        )
        rec1 = make_record(
            'workstation:pi:s1', 'Updated server package naming',
            [new_workstream_entry(
                'Shared server rename',
                'Rename server and client documentation across repositories',
                'in progress', ['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec1, job1))

        job2 = make_job(
            'workstation:pi:s2', 'repo-beta', '2026-11-28T19:00:00Z',
            events=[{'id': 'E2', 'type': 'commit', 'text': 'Docs side commit'}],
            workstreams=[{'id': 'shared-server-rename'}],
        )
        rec2 = make_record(
            'workstation:pi:s2', 'Updated companion docs repository',
            [ref_workstream_entry('shared-server-rename', 'unchanged', [])],
        )
        self.assertEqual([], tr.add_record(rec2, job2))

        data = tr.page_data()
        self.assertEqual(1, len(data['workstreams']))
        self.assertEqual('shared-server-rename', data['workstreams'][0]['id'])
        self.assertEqual(['repo-alpha', 'repo-beta'], data['workstreams'][0]['repos'])

    def test_second_record_never_changes_first_stored_line(self):
        job1 = make_job(
            'workstation:pi:s1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'First commit'}],
        )
        rec1 = make_record(
            'workstation:pi:s1', 'Added first session record',
            [new_workstream_entry(
                'Append only store',
                'Keep stored session lines immutable across later writes',
                'in progress', ['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec1, job1))
        records_path = self.store / 'records.jsonl'
        first_line_before = records_path.read_text(encoding='utf-8').splitlines()[0]

        job2 = make_job(
            'workstation:pi:s2', 'repo-alpha', '2026-11-28T19:00:00Z',
            events=[{
                'id': 'E2', 'type': 'merge', 'text': 'Merged branch into main',
                'integration': True,
            }],
            workstreams=[{'id': 'append-only-store'}],
        )
        rec2 = make_record(
            'workstation:pi:s2', 'Merged append only store branch',
            [ref_workstream_entry('append-only-store', 'merged', ['E2'])],
        )
        self.assertEqual([], tr.add_record(rec2, job2))
        lines_after = records_path.read_text(encoding='utf-8').splitlines()
        self.assertEqual(2, len(lines_after))
        self.assertEqual(first_line_before, lines_after[0])

    def test_a_line_separator_in_an_event_text_keeps_the_store_readable(self):
        job = make_job(
            'workstation:pi:s1', 'repo-alpha', '2026-11-28T18:00:00Z',
            events=[{'id': 'E1', 'type': 'commit', 'text': 'First part\u2028second part'}],
        )
        rec = make_record(
            'workstation:pi:s1', 'Added first session record',
            [new_workstream_entry(
                'Append only store',
                'Keep stored session lines immutable across later writes',
                'in progress', ['E1'],
            )],
        )
        self.assertEqual([], tr.add_record(rec, job))
        self.assertEqual('in progress', tr.page_data()['workstreams'][0]['stage'])


if __name__ == '__main__':
    unittest.main()

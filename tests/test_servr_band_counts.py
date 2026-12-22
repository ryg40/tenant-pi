"""The count badges of the band: the artifacts not opened and the Walkr sessions that wait (band_counts.py), and the
read and the badge script of a server-drawn band (servr_server.py)."""
import datetime
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from tests.test_servr import Scratch, request
from tests.test_servr_walkr import SERVER_DIR

sys.dont_write_bytecode = True
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
import band_counts  # noqa: E402

ROLLOUT = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)
SESSION_ID = '20261209T120000Z-'


def artifact(slug, created, archived=None):
    meta = {'slug': slug, 'createdAt': created}
    if archived:
        meta['archivedAt'] = archived
    return meta


class ArtifactrCountTests(unittest.TestCase):
    def test_only_a_live_new_artifact_that_the_user_has_not_opened_counts(self):
        items = [artifact('new', '2026-12-09T13:00:00Z'), artifact('seen', '2026-12-09T13:00:00Z'),
                 artifact('archived', '2026-12-09T13:00:00Z', archived='2026-12-09T14:00:00Z'),
                 artifact('before', '2026-12-09T11:00:00Z')]
        self.assertEqual(['new'], band_counts.unseen(items, ROLLOUT, {'seen'}))

    def test_the_first_read_records_the_rollout_and_a_view_marks_one_user_only(self):
        with tempfile.TemporaryDirectory() as folder:
            marks = band_counts.SeenMarks(Path(folder) / band_counts.SEEN_FILE, clock=lambda: ROLLOUT)
            items = [artifact('old', '2026-12-01T00:00:00Z'), artifact('new', '2026-12-10T00:00:00Z'),
                     artifact('later', '2026-12-11T00:00:00Z')]
            self.assertEqual(['new', 'later'], marks.unseen('admin', items))
            marks.mark('admin', 'new', items)
            # A new reader of the same file: the marks and the rollout time stay. The open of one user leaves the
            # mark "New" of the other user.
            again = band_counts.SeenMarks(marks.path, clock=lambda: ROLLOUT + datetime.timedelta(days=30))
            self.assertEqual(['later'], again.unseen('admin', items))
            self.assertEqual(['new', 'later'], again.unseen('other', items))


def write_session(root, number, record):
    name = f'{SESSION_ID}{number:012x}'
    folder = Path(root) / 'sessions' / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'session.json').write_text(json.dumps({'sessionId': name, **record}))


class WalkrCountTests(unittest.TestCase):
    def test_a_waiting_session_counts_and_a_submitted_one_does_not(self):
        with tempfile.TemporaryDirectory() as folder:
            compare, feedback = Path(folder) / 'compare', Path(folder) / 'feedback'
            write_session(compare, 1, {'status': 'open'})
            write_session(compare, 2, {'status': 'submitted'})
            write_session(feedback, 3, {'status': 'open', 'items': [{'itemId': 'a', 'status': 'open',
                                                                      'response': None}]})
            write_session(feedback, 4, {'status': 'submitted', 'items': []})
            waiting = band_counts.WalkrWaiting((compare, feedback))
            self.assertEqual(2, waiting.count())
            # A waiting session that is then submitted no longer counts.
            write_session(compare, 1, {'status': 'submitted'})
            self.assertEqual(1, waiting.count())
            # An archived session leaves the count: Walkr moves its folder out of sessions/ (store-archive.js).
            (compare / 'archive').mkdir()
            write_session(compare, 6, {'status': 'open'})
            self.assertEqual(2, waiting.count())
            name = f'{SESSION_ID}{6:012x}'
            (compare / 'sessions' / name).rename(compare / 'archive' / name)
            self.assertEqual(1, waiting.count())
            # A Splice session with a pick waits for the agent.
            write_session(feedback, 7, {'status': 'open', 'items': [], 'relay': {'choice': {'actionId': 'p'}}})
            self.assertEqual(1, waiting.count())
            # A malformed Feedback record does not drop the count of the valid sessions.
            write_session(feedback, 5, {'status': 'open', 'items': 1})
            self.assertEqual(1, waiting.count())

    def test_no_count_when_walkr_is_not_installed(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(band_counts.WalkrWaiting((folder, folder), installed=lambda: False).count())


class BandServerTests(unittest.TestCase):
    def counts(self):
        status, _, body = request(self.port, '/api/v1/band/counts')
        self.assertEqual(200, status)
        return json.loads(body)['counts']

    def test_seen_writes_preserve_other_marks_and_the_store_and_refuse_unauthorized_changes(self):
        scratch = Scratch(self)
        slugs = [scratch.upload(f'{name}.md', f'# {name}') for name in ('one', 'two', 'three', 'four')]
        scratch.ok('archive', slugs[-1])
        path = scratch.state.with_name(band_counts.SEEN_FILE)
        marks = band_counts.SeenMarks(path, clock=lambda: ROLLOUT)
        # Avoid dependence on the test machine's date.
        for slug in slugs:
            meta = scratch.store / slug / 'meta.json'
            meta.write_text(json.dumps(json.loads(meta.read_text()) | {'createdAt': '2026-12-10T12:00:00Z'}))
        items = [artifact(s, '2026-12-10T12:00:00Z') for s in slugs]
        marks.mark('admin', slugs[0], items)
        marks.mark('other', slugs[2], items)
        scratch.servr_ok('start')
        self.port = scratch.port
        before = {slug: scratch.files(slug) for slug in slugs}
        original = path.read_bytes()
        headers = {'Origin': f'http://127.0.0.1:{self.port}', 'Content-Type': 'application/json'}

        def post(slug, fields=headers, token=True, body=b'{}'):
            return request(self.port, '/api/seen/' + slug, method='POST', headers=fields, token=token, body=body)[0]

        self.assertEqual(401, post(slugs[1], token=False))
        self.assertEqual(403, post(slugs[1], headers | {'Origin': 'null'}))
        self.assertEqual(409, post(slugs[-1]))
        self.assertEqual(404, post('x' * 32))
        self.assertEqual(original, path.read_bytes())
        self.assertEqual(200, post(slugs[1], body=b'{"user":"other"}'))
        self.assertEqual(200, post(slugs[2]))
        self.assertEqual([], self.counts()['artifactr']['slugs'])
        self.assertEqual({'admin': sorted(slugs[:3]), 'other': [slugs[2]]}, json.loads(path.read_text())['users'])
        self.assertEqual(before, {slug: scratch.files(slug) for slug in slugs})

    def test_marking_another_artifact_keeps_a_mark_when_its_metadata_is_unreadable(self):
        scratch = Scratch(self)
        a, b = [scratch.upload(f'{name}.md', f'# {name}') for name in ('a', 'b')]
        marks = band_counts.SeenMarks(scratch.state.with_name(band_counts.SEEN_FILE), clock=lambda: ROLLOUT)
        marks.ensure()
        items = [artifact(slug, '2026-12-10T12:00:00Z') for slug in (a, b)]
        for item in items:
            path = scratch.store / item['slug'] / 'meta.json'
            path.write_text(json.dumps(json.loads(path.read_text()) | item))
        scratch.servr_ok('start')
        headers = {'Origin': f'http://127.0.0.1:{scratch.port}', 'Content-Type': 'application/json'}

        def mark(slug):
            status, _, _ = request(scratch.port, '/api/seen/' + slug, method='POST', headers=headers, body=b'{}')
            self.assertEqual(200, status)

        mark(a)
        path = scratch.store / a / 'meta.json'
        original = path.read_bytes()
        path.write_text('invalid')
        try:
            mark(b)
        finally:
            path.write_bytes(original)
        self.assertEqual([], marks.unseen('admin', items))

    def test_a_server_drawn_band_loads_the_badges_and_a_view_opens_an_artifact(self):
        scratch = Scratch(self)
        scratch.upload('before.html', '<h1>Before</h1>\n')
        scratch.servr_ok('start')
        self.port = scratch.port
        # An artifact of before the first start counts as opened.
        self.assertEqual(0, self.counts()['artifactr']['count'])
        slug = scratch.upload('after.html', '<h1>After</h1>\n')
        # createdAt has whole seconds: put the new artifact after the rollout second, and load /artifactr (which
        # reads the store fresh) so the count read does not wait on STATE_SECONDS.
        meta_path = scratch.store / slug / 'meta.json'
        meta = json.loads(meta_path.read_text())
        meta['createdAt'] = band_counts.iso(band_counts.now_utc() + datetime.timedelta(seconds=60))
        meta_path.write_text(json.dumps(meta) + '\n')
        status, _, body = request(self.port, '/artifactr')
        self.assertEqual(200, status)
        sources = re.findall(r'<script[^>]*\ssrc="([^"]*)"', body.decode())
        script = next(src for src in sources if src.partition('?')[0] == '/static/band-counts.js')
        self.assertEqual(200, request(self.port, script)[0])
        entry = self.counts()['artifactr']
        # The read names the artifacts of the count: the rows of the list with the mark "New".
        self.assertEqual((1, [slug]), (entry['count'], entry['slugs']))
        self.assertTrue(entry['label'])
        self.assertEqual(200, request(self.port, f'/v/{slug}')[0])
        entry = self.counts()['artifactr']
        self.assertEqual((0, []), (entry['count'], entry['slugs']))


if __name__ == '__main__':
    unittest.main()

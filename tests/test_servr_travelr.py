"""The /travelr page of servr: escaping of data text, error page for bad JSON with live /healthz,
and refusal of unsafe href schemes."""
from html.parser import HTMLParser
import json
import unittest

from tests.test_servr import Scratch, request


def page_json_path(scratch):
    path = scratch.state.parent / 'travelr' / 'page.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def minimal_page(**overrides):
    data = {
        'schemaVersion': 3,
        'generatedAt': '2026-11-28T21:00:00Z',
        'staleIssueDays': 14,
        'sessions': [],
        'initiatives': [],
        'workstreams': [],
        'repos': [],
        'proposedUpdates': [],
    }
    data.update(overrides)
    return data


class AnchorCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href')
            if href is not None:
                self.hrefs.append(href)


class TravelrPageTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Scratch(self)
        self.scratch.servr_ok('start')
        self.port = self.scratch.port

    def test_html_characters_in_workstream_title_arrive_escaped(self):
        marker = 'ws-escape-7k2'
        raw_title = '<' + f'script>alert("{marker}")</' + 'script>'
        data = minimal_page(
            workstreams=[{
                'id': 'ws-1',
                'title': raw_title,
                'purpose': 'Check escaping',
                'stage': 'in progress',
                'stageNote': None,
                'initiative': 'unsorted',
                'repos': ['demo-repo'],
                'milestone': None,
                'milestoneDate': None,
                'milestoneSource': None,
                'nextStep': 'unknown',
                'updatedAt': '2026-11-28T20:00:00Z',
                'issues': [],
            }],
            repos=[{
                'name': 'demo-repo',
                'lastSessionAt': '2026-11-28T20:00:00Z',
                'unsortedIssues': [],
                'issuesReadAt': None,
            }],
        )
        page_json_path(self.scratch).write_text(json.dumps(data), encoding='utf-8')
        status, _, body = request(self.port, '/travelr')
        self.assertEqual(200, status)
        self.assertNotIn(raw_title.encode('utf-8'), body)
        escaped = '&lt;' + f'script&gt;alert(&quot;{marker}&quot;)&lt;/' + 'script&gt;'
        self.assertIn(escaped.encode('utf-8'), body)

    def test_invalid_json_gives_200_error_line_and_healthz_stays_ok(self):
        target = page_json_path(self.scratch)
        # Not JSON; then valid JSON with a value that the page code cannot draw (half of a surrogate pair).
        for content in ('{not valid json', json.dumps(minimal_page(repos=[{'name': 'a\ud800b'}]))):
            target.write_text(content, encoding='utf-8')
            status, _, body = request(self.port, '/travelr')
            self.assertEqual(200, status)
            self.assertIn(str(target), body.decode('utf-8'))
        h_status, _, h_body = request(self.port, '/healthz')
        self.assertEqual(200, h_status)
        self.assertEqual('ok', json.loads(h_body)['status'])

    def test_unsafe_href_scheme_gives_no_link(self):
        bad_scheme = 'javascript' + ':alert(1)'
        label = 'bad-src-marker'
        data = minimal_page(
            sessions=[{
                'sessionKey': 'host:pi:s1',
                'endedAt': '2026-11-28T20:30:00Z',
                'repo': 'demo-repo',
                'host': 'host',
                'outcome': 'Finished check',
                'state': 'ok',
                'source': {'kind': 'session', 'label': label, 'href': bad_scheme},
            }],
            workstreams=[{
                'id': 'ws-1',
                'title': 'Check link scheme',
                'purpose': 'Keep unsafe hrefs out of anchor tags',
                'stage': 'in progress',
                'stageNote': None,
                'initiative': 'unsorted',
                'repos': ['demo-repo'],
                'milestone': 'Recorded ref',
                'milestoneDate': '2026-11-28',
                'milestoneSource': {'kind': 'commit', 'label': 'ms-ref-marker', 'href': bad_scheme},
                'nextStep': 'unknown',
                'updatedAt': '2026-11-28T20:30:00Z',
                'issues': [{
                    'number': 7,
                    'title': 'Issue with bad scheme',
                    'state': 'open',
                    'labels': [],
                    'updatedAt': '2026-11-28',
                    'comments': 0,
                    'href': bad_scheme,
                    'stale': None,
                }],
            }],
            repos=[{
                'name': 'demo-repo',
                'lastSessionAt': '2026-11-28T20:30:00Z',
                'unsortedIssues': [],
                'issuesReadAt': None,
            }],
        )
        page_json_path(self.scratch).write_text(json.dumps(data), encoding='utf-8')
        status, _, body = request(self.port, '/travelr')
        self.assertEqual(200, status)
        text = body.decode('utf-8')
        self.assertIn(label, text)
        self.assertIn('ms-ref-marker', text)
        collector = AnchorCollector()
        collector.feed(text)
        collector.close()
        schemes = {h.partition(':')[0].lower() for h in collector.hrefs if ':' in h}
        self.assertEqual(set(), schemes - {'http', 'https'}, collector.hrefs)


if __name__ == '__main__':
    unittest.main()

"""Unit tests of the stale-result rule shared by the Chatr inbox (/chat) and Configuratr (/configuratr):
- an answer from the last result does not wait for a running refresh;
- an old result never shows as fresh (its age and timestamp are those of the result, not of the request);
- a failed refresh keeps the last result and its old age, reports the failure, and recovers on a later success;
- only one refresh runs at a time across concurrent readers.
Uses fake slow commands and an injected clock, never the real bridge or kit_inventory.py."""
from html.parser import HTMLParser
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

SERVER_DIR = str(Path(__file__).resolve().parents[1] / 'packages/servr/server')


def load_modules():
    with mock.patch.object(sys, 'dont_write_bytecode', True), mock.patch.object(sys, 'path', [SERVER_DIR] + sys.path):
        import chat_front
        import configuratr_page
        import last_result
    return last_result, chat_front, configuratr_page


def terminal(address, name):
    return {'address': address, 'name': name, 'machine': None, 'space': 'demo', 'agent': 'claude-code',
            'state': 'idle', 'kind': None, 'chat': 'record', 'can_send': True}


def elements_by_id(markup):
    """Map element id -> attribute dict for elements in `markup`."""
    found = {}

    class Finder(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attr_map = dict(attrs)
            if 'id' in attr_map:
                found[attr_map['id']] = attr_map

    Finder().feed(markup)
    return found


def scratch_kit(folder):
    kit = Path(folder)
    (kit / 'config').mkdir(parents=True)
    (kit / 'config' / 'catalog.json').write_text(json.dumps({
        'groups': [{'id': 'mark-group', 'title': 'Mark'}],
        'items': [{'name': 'mark-item', 'group': 'mark-group', 'title': 'Mark Item'}],
    }))
    (kit / 'config' / 'manifest.json').write_text(json.dumps({}))
    return kit


class FakeClock:
    """Deterministic monotonic + wall clock for stale-result tests."""

    def __init__(self, mono=100.0, wall=1_700_000_000.0):
        self.mono = mono
        self.wall = wall

    def advance(self, seconds):
        self.mono += seconds
        self.wall += seconds

    def monotonic(self):
        return self.mono

    def time(self):
        return self.wall


class StaleResultTests(unittest.TestCase):
    def setUp(self):
        self.last_result, self.chat_front, self.configuratr_page = load_modules()

    def test_stale_answer_does_not_wait_for_running_refresh(self):
        # Defect: a stale request blocks until the slow child command finishes instead of returning the last result.
        clock = FakeClock()
        chat_started, chat_release = threading.Event(), threading.Event()
        chat_calls = [0]

        def slow_chat():
            chat_calls[0] += 1
            if chat_calls[0] == 1:
                return 'ok', [terminal('t1', 'pane-v1')]
            chat_started.set()
            chat_release.wait(timeout=5)
            return 'ok', [terminal('t2', 'pane-v2')]

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=2, runner=slow_chat, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)
        self.addCleanup(chat_release.set)

        first = terminals.body()
        self.assertIn('pane-v1', first)
        self.assertEqual(1, chat_calls[0])

        # Move past TTL: body() returns the old list immediately while slow_chat is still blocked on chat_release.
        clock.advance(5)
        stale = terminals.body()
        self.assertTrue(chat_started.wait(timeout=2))
        self.assertFalse(chat_release.is_set())
        self.assertIn('pane-v1', stale)
        self.assertNotIn('pane-v2', stale)

        chat_release.set()
        self.assertTrue(terminals._cache.wait_idle(timeout=2))
        updated = terminals.body()
        self.assertIn('pane-v2', updated)

        # Same non-blocking rule for Configuratr Inventory.
        inv_started, inv_release = threading.Event(), threading.Event()
        inv_calls = [0]

        def slow_inventory(_kit, _profile):
            inv_calls[0] += 1
            if inv_calls[0] == 1:
                return {'items': {'mark-item': {'name': 'mark-item', 'installed': True, 'active': True}}, 'error': None}
            inv_started.set()
            inv_release.wait(timeout=5)
            return {'items': {'mark-item': {'name': 'mark-item', 'installed': True, 'active': False}}, 'error': None}

        inventory = self.configuratr_page.Inventory(
            run=slow_inventory, ttl=60, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(inventory.stop)
        self.addCleanup(inv_release.set)

        first_inv = inventory.read('/kit', '/profile')
        self.assertTrue(first_inv['items']['mark-item']['active'])

        clock.advance(75)
        stale_inv = inventory.read('/kit', '/profile')
        self.assertTrue(inv_started.wait(timeout=2))
        self.assertFalse(inv_release.is_set())
        self.assertTrue(stale_inv['items']['mark-item']['active'])

        inv_release.set()
        self.assertTrue(inventory._cache.wait_idle(timeout=2))
        updated_inv = inventory.read('/kit', '/profile')
        self.assertFalse(updated_inv['items']['mark-item']['active'])

    def test_old_result_shows_result_age_not_request_time(self):
        # Defect: an old cached result is displayed with the request time or age 0 as if it were fresh.
        clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_utc = self.last_result.utc_text(clock.wall)
        release = threading.Event()
        chat_calls = [0]

        def chat_runner():
            chat_calls[0] += 1
            if chat_calls[0] == 1:
                return 'ok', [terminal('t1', 'pane-v1')]
            release.wait(timeout=5)
            return 'ok', [terminal('t1', 'pane-v1')]

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=2, runner=chat_runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)
        self.addCleanup(release.set)

        terminals.body()
        clock.advance(125)
        request_utc = self.last_result.utc_text(clock.wall)
        self.assertNotEqual(original_utc, request_utc)

        body = terminals.body()
        by_id = elements_by_id(body)
        self.assertIn('inbox-age', by_id)
        self.assertEqual('125', by_id['inbox-age'].get('data-age-seconds'))
        self.assertEqual(original_utc, by_id['inbox-age'].get('data-fetched-at'))
        self.assertNotIn(request_utc, body)

        # Configuratr inventory: timestamp and age reflect the reading, not the request.
        inv_clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        inv_release = threading.Event()
        inv_calls = [0]

        def inv_runner(_kit, _profile):
            inv_calls[0] += 1
            if inv_calls[0] == 1:
                return {'items': {'mark-item': {'name': 'mark-item', 'installed': True, 'active': True}}, 'error': None}
            inv_release.wait(timeout=5)
            return {'items': {'mark-item': {'name': 'mark-item', 'installed': True, 'active': True}}, 'error': None}

        inventory = self.configuratr_page.Inventory(
            run=inv_runner, ttl=60, monotonic=inv_clock.monotonic, wall=inv_clock.time)
        self.addCleanup(inventory.stop)
        self.addCleanup(inv_release.set)

        inventory.read('/kit', '/profile')
        inv_clock.advance(125)
        reading = inventory.read('/kit', '/profile')
        self.assertEqual(125, int(reading['age']))
        self.assertIn(original_utc, reading['time'])
        self.assertNotIn(request_utc, reading['time'])

    def test_failed_refresh_keeps_last_result_and_old_age_and_reports_failure(self):
        # Defect: a failed refresh drops the last result, resets its age to fresh, or hides the refresh failure.
        clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_utc = self.last_result.utc_text(clock.wall)
        chat_phase = [0]

        def chat_runner():
            chat_phase[0] += 1
            if chat_phase[0] == 1:
                return 'ok', [terminal('t1', 'pane-kept')]
            if chat_phase[0] == 2:
                return 'err', self.chat_front.list_failure()
            return 'ok', [terminal('t2', 'pane-recovered')]

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=20, runner=chat_runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)

        terminals.body()
        clock.advance(90)
        terminals.body()
        self.assertTrue(terminals._cache.wait_idle(timeout=2))

        clock.advance(10)
        after_fail = terminals.body()
        by_id = elements_by_id(after_fail)
        self.assertIn('pane-kept', after_fail)
        self.assertIn('inbox-refresh-error', by_id)
        self.assertEqual('100', by_id['inbox-age'].get('data-age-seconds'))
        self.assertEqual(original_utc, by_id['inbox-age'].get('data-fetched-at'))
        self.assertEqual(2, chat_phase[0])

        # Recovery after TTL: new list replaces old, error clears, timestamp advances.
        clock.advance(15)
        terminals.body()
        self.assertTrue(terminals._cache.wait_idle(timeout=2))
        recovered_utc = self.last_result.utc_text(clock.wall)
        after_recover = terminals.body()
        by_id = elements_by_id(after_recover)
        self.assertIn('pane-recovered', after_recover)
        self.assertNotIn('inbox-refresh-error', by_id)
        self.assertEqual('0', by_id['inbox-age'].get('data-age-seconds'))
        self.assertEqual(recovered_utc, by_id['inbox-age'].get('data-fetched-at'))
        self.assertEqual(3, chat_phase[0])

        # Same rule on Configuratr Inventory + gather + render.
        inv_clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        inv_phase = [0]

        def inv_runner(_kit, _profile):
            inv_phase[0] += 1
            if inv_phase[0] == 1:
                return {'items': {'mark-item': {'name': 'mark-item', 'installed': True, 'active': True}}, 'error': None}
            if inv_phase[0] == 2:
                return {'items': {}, 'error': 'The inventory failed with exit status 2.'}
            return {'items': {'mark-item': {'name': 'mark-item', 'installed': True, 'active': False}}, 'error': None}

        inventory = self.configuratr_page.Inventory(
            run=inv_runner, ttl=60, monotonic=inv_clock.monotonic, wall=inv_clock.time)
        self.addCleanup(inventory.stop)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        kit = scratch_kit(Path(temp.name) / 'kit')
        cfg = {'configuratr': {'kit': str(kit)}}

        data1 = self.configuratr_page.gather(cfg, inventory, home=temp.name)
        self.assertEqual('on', data1['groups'][0]['items'][0]['state'])
        self.assertIsNone(data1['inventoryError'])

        inv_clock.advance(90)
        self.configuratr_page.gather(cfg, inventory, home=temp.name)
        self.assertTrue(inventory._cache.wait_idle(timeout=2))

        inv_clock.advance(10)
        data_fail = self.configuratr_page.gather(cfg, inventory, home=temp.name)
        self.assertEqual('on', data_fail['groups'][0]['items'][0]['state'])
        self.assertIn(original_utc, data_fail['time'])
        self.assertIsNotNone(data_fail['inventoryError'])
        self.assertIn('cfg-alert', self.configuratr_page.render(data_fail))

        # Recovery after TTL: state updates and error clears.
        inv_clock.advance(65)
        self.configuratr_page.gather(cfg, inventory, home=temp.name)
        self.assertTrue(inventory._cache.wait_idle(timeout=2))
        data_ok = self.configuratr_page.gather(cfg, inventory, home=temp.name)
        self.assertEqual('off', data_ok['groups'][0]['items'][0]['state'])
        self.assertIsNone(data_ok['inventoryError'])

    def test_only_one_refresh_runs_at_a_time(self):
        # Defect: concurrent stale requests spawn multiple child processes instead of sharing one background refresh.
        for kind in ('chat', 'configuratr'):
            with self.subTest(kind=kind):
                clock = FakeClock()
                started, release = threading.Event(), threading.Event()
                lock = threading.Lock()
                active = [0]
                peak = [0]
                calls = [0]

                def make_run(is_chat):
                    def run(*_args):
                        with lock:
                            calls[0] += 1
                            call_num = calls[0]
                            active[0] += 1
                            peak[0] = max(peak[0], active[0])
                        try:
                            if call_num > 1:
                                started.set()
                                release.wait(timeout=5)
                            if is_chat:
                                return 'ok', [terminal('t1', f'v{call_num}')]
                            return {'items': {'mark-item': {'name': 'mark-item', 'installed': True,
                                                            'active': call_num == 1}}, 'error': None}
                        finally:
                            with lock:
                                active[0] -= 1
                    return run

                if kind == 'chat':
                    subject = self.chat_front.Terminals(
                        lambda _line: None, ttl=2, runner=make_run(True), monotonic=clock.monotonic, wall=clock.time)
                    read_one = subject.body
                else:
                    subject = self.configuratr_page.Inventory(
                        run=make_run(False), ttl=60, monotonic=clock.monotonic, wall=clock.time)
                    read_one = lambda: subject.read('/kit', '/profile')
                self.addCleanup(subject.stop)
                self.addCleanup(release.set)

                read_one()
                self.assertEqual(1, calls[0])
                clock.advance(120)

                barrier = threading.Barrier(8)
                results = []
                errors = []

                def reader():
                    try:
                        barrier.wait(timeout=2)
                        results.append(read_one())
                    except Exception as exc:
                        errors.append(exc)

                threads = [threading.Thread(target=reader) for _ in range(8)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=2)

                self.assertEqual([], errors)
                self.assertEqual(8, len(results))
                self.assertTrue(started.wait(timeout=2))
                self.assertFalse(release.is_set())
                self.assertEqual(1, peak[0])
                self.assertEqual(2, calls[0])

                release.set()
                self.assertTrue(subject._cache.wait_idle(timeout=2))

    def test_warm_cache_returns_bridge_missing_when_bridge_program_is_removed(self):
        # Defect: moving the program() check below the warm cache read serves a stale 200 list after bridge removal.
        clock = FakeClock()
        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=60, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)

        with mock.patch.object(self.chat_front, 'program', return_value='/fake/herdr-chat-bridge'), \
             mock.patch.object(self.chat_front.Terminals, 'run',
                               return_value=('ok', [terminal('t1', 'pane-warm')], None)):
            status, payload = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-warm', payload['groups'][0]['rows'][0]['name'])

        with mock.patch.object(self.chat_front, 'program', return_value=None):
            status, payload = terminals.list_json()
            result, snap = terminals.snapshot()
            html = terminals.body()
        self.assertEqual(503, status)
        self.assertEqual('bridge_missing', payload['error']['code'])
        self.assertEqual('missing', result[0])
        self.assertIsNone(snap)
        self.assertNotIn('pane-warm', json.dumps(payload))
        self.assertNotIn('pane-warm', html)

    def test_chat_list_runner_exception_returns_502_and_hides_exception_text(self):
        # Defect: dropping the local except Exception in Terminals._run_once falls through to 503 busy or leaks text.
        clock = FakeClock()
        logs = []
        marker = 'private-list-exception-marker'

        def failing_runner():
            raise RuntimeError(f'boom {marker}')

        terminals = self.chat_front.Terminals(
            logs.append, ttl=60, runner=failing_runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)

        status, payload = terminals.list_json()
        html = terminals.body()

        self.assertEqual(502, status)
        self.assertEqual('list_failed', payload['error']['code'])
        self.assertIn('chat: list: RuntimeError', logs)
        self.assertNotIn(marker, json.dumps(payload))
        self.assertNotIn(marker, html)
        self.assertFalse(any(marker in line for line in logs))

    def test_list_json_reports_freshness_and_refresh_failure_without_leaking_error(self):
        # Defect: list_json omits freshness/failure fields, resets age on failed refresh, or leaks refresh error text.
        clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_iso = self.last_result.utc_iso(clock.wall)
        started, release = threading.Event(), threading.Event()
        marker = 'private-refresh-error-marker'
        phase = [0]

        def runner():
            phase[0] += 1
            if phase[0] == 1:
                return 'ok', [terminal('t1', 'pane-kept')], None
            if phase[0] == 2:
                started.set()
                release.wait(timeout=5)
                return 'err', self.chat_front.list_failure(f' ({marker})'), (502, 'no_core', f'down {marker}')
            return 'ok', [terminal('t2', 'pane-recovered')], None

        terminals = self.chat_front.Terminals(
            lambda _line: None, ttl=20, runner=runner, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(terminals.stop)
        self.addCleanup(release.set)

        status, first = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-kept', first['groups'][0]['rows'][0]['name'])
        self.assertEqual(original_iso, first['fetched_at'])
        self.assertIs(int, type(first['age_seconds']))
        self.assertEqual(0, first['age_seconds'])
        self.assertIs(False, first['refreshing'])
        self.assertIs(False, first['refresh_failed'])

        # Past TTL while background refresh is in flight: old list, advancing age, refreshing=True.
        clock.advance(90)
        status, during = terminals.list_json()
        self.assertTrue(started.wait(timeout=2))
        self.assertEqual(200, status)
        self.assertEqual('pane-kept', during['groups'][0]['rows'][0]['name'])
        self.assertEqual(original_iso, during['fetched_at'])
        self.assertEqual(90, during['age_seconds'])
        self.assertIs(True, during['refreshing'])
        self.assertIs(False, during['refresh_failed'])

        # Background refresh fails: still 200 with old list, refresh_failed=True, no error text or code in JSON.
        release.set()
        self.assertTrue(terminals._cache.wait_idle(timeout=2))
        clock.advance(10)
        status, after_fail = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-kept', after_fail['groups'][0]['rows'][0]['name'])
        self.assertEqual(original_iso, after_fail['fetched_at'])
        self.assertEqual(100, after_fail['age_seconds'])
        self.assertIs(False, after_fail['refreshing'])
        self.assertIs(True, after_fail['refresh_failed'])
        encoded = json.dumps(after_fail)
        self.assertNotIn(marker, encoded)
        self.assertNotIn('no_core', encoded)
        self.assertNotIn('error', after_fail)

        # Later successful refresh clears refresh_failed and advances fetched_at.
        clock.advance(15)
        terminals.list_json()
        self.assertTrue(terminals._cache.wait_idle(timeout=2))
        recovered_iso = self.last_result.utc_iso(clock.wall)
        status, after_recover = terminals.list_json()
        self.assertEqual(200, status)
        self.assertEqual('pane-recovered', after_recover['groups'][0]['rows'][0]['name'])
        self.assertEqual(recovered_iso, after_recover['fetched_at'])
        self.assertEqual(0, after_recover['age_seconds'])
        self.assertIs(False, after_recover['refreshing'])
        self.assertIs(False, after_recover['refresh_failed'])


if __name__ == '__main__':
    unittest.main()

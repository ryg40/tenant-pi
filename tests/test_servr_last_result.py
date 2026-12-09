"""Unit tests of the stale-result rule used by Configuratr (/configuratr):
- an answer from the last result does not wait for a running refresh;
- an old result never shows as fresh (its age and timestamp are those of the result, not of the request);
- a failed refresh keeps the last result and its old age, reports the failure, and recovers on a later success;
- only one refresh runs at a time across concurrent readers.
Uses fake slow commands and an injected clock, never kit_inventory.py."""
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
        import configuratr_page
        import last_result
    return last_result, configuratr_page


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
        self.last_result, self.configuratr_page = load_modules()

    def test_stale_answer_does_not_wait_for_running_refresh(self):
        # Defect: a stale request blocks until the slow child command finishes instead of returning the last result.
        clock = FakeClock()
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
        inv_clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_utc = self.last_result.utc_text(inv_clock.wall)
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
        request_utc = self.last_result.utc_text(inv_clock.wall)
        self.assertNotEqual(original_utc, request_utc)
        reading = inventory.read('/kit', '/profile')
        self.assertEqual(125, int(reading['age']))
        self.assertIn(original_utc, reading['time'])
        self.assertNotIn(request_utc, reading['time'])

    def test_failed_refresh_keeps_last_result_and_old_age_and_reports_failure(self):
        # Defect: a failed refresh drops the last result, resets its age to fresh, or hides the refresh failure.
        inv_clock = FakeClock(mono=100.0, wall=1_700_000_000.0)
        original_utc = self.last_result.utc_text(inv_clock.wall)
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
        clock = FakeClock()
        started, release = threading.Event(), threading.Event()
        lock = threading.Lock()
        active = [0]
        peak = [0]
        calls = [0]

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
                return {'items': {'mark-item': {'name': 'mark-item', 'installed': True,
                                                'active': call_num == 1}}, 'error': None}
            finally:
                with lock:
                    active[0] -= 1

        subject = self.configuratr_page.Inventory(
            run=run, ttl=60, monotonic=clock.monotonic, wall=clock.time)
        self.addCleanup(subject.stop)
        self.addCleanup(release.set)

        subject.read('/kit', '/profile')
        self.assertEqual(1, calls[0])
        clock.advance(120)

        barrier = threading.Barrier(8)
        results = []
        errors = []

        def reader():
            try:
                barrier.wait(timeout=2)
                results.append(subject.read('/kit', '/profile'))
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


if __name__ == '__main__':
    unittest.main()

"""scripts/walkr_phone.py refuses a folder that is not its scratch folder before it writes or starts anything."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'scripts'))
import walkr_phone  # noqa: E402


class ScratchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='walkr-phone-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / 'home'
        self.home.mkdir()

    def refused(self, folder):
        with self.assertRaises(walkr_phone.Refused) as caught:
            walkr_phone.check_scratch(str(folder), home=self.home)
        self.assertEqual(2, caught.exception.code)

    def test_a_folder_with_a_walkr_record_and_no_mark_is_refused_and_unchanged(self):
        # A fake record of a running Walkr server: the folder is a state folder, not a scratch folder of the run.
        state = self.base / 'state'
        (state / '.human-review').mkdir(parents=True)
        record = state / '.human-review' / 'server.json'
        record.write_text(json.dumps({'port': 4801, 'pid': os.getpid(), 'token': '0' * 32, 'protocol': 14}))
        before = sorted(p.name for p in state.rglob('*'))
        self.refused(state)
        self.assertEqual(before, sorted(p.name for p in state.rglob('*')))
        # The live state folders of the user, a folder inside one, the home, a relative path: each is refused.
        for folder in (self.home / '.human-review', self.home / '.local/.walkr/compare', self.home,
                       self.home / '.config', 'relative/scratch'):
            with self.subTest(folder=str(folder)):
                self.refused(folder)
        self.assertFalse((self.home / '.human-review').exists())

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('node'), 'requires macOS and Node')
    def test_stop_ends_the_scratch_server_and_spares_the_wrong_process_in_its_record(self):
        scratch = walkr_phone.check_scratch(str(self.base / 'new'), home=self.home)
        env = walkr_phone.form_env(scratch, 'classic', walkr_phone.free_port(), app=False)
        env['HUMAN_REVIEW_IDLE_MS'] = '15000'  # Bound cleanup on failure, beyond the wait for stop.
        record = Path(env['HUMAN_REVIEW_STATE_DIR']) / 'server.json'
        with subprocess.Popen(['node', walkr_phone.WALKR / 'src/server-entry.js'], env=env) as server, \
                subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                 env=env, stdin=subprocess.PIPE) as other:
            for _ in range(100):
                if record.is_file() and record.stat().st_size:
                    break
                time.sleep(0.05)
            data = json.loads(record.read_text())
            self.assertEqual(server.pid, data['pid'])
            record.write_text(json.dumps({**data, 'pid': other.pid}))
            walkr_phone.stop(env, scratch, False)
            self.assertEqual(0, server.wait(timeout=5))
            self.assertIsNone(other.poll())

    def test_a_new_folder_is_marked_and_a_child_environment_outside_it_is_refused(self):
        scratch = walkr_phone.check_scratch(str(self.base / 'new'), home=self.home)
        self.assertTrue((scratch / walkr_phone.MARKER).is_file())
        env = walkr_phone.form_env(scratch, 'classic', 40000, app=False)
        self.assertEqual(env, walkr_phone.check_env(env, scratch))
        for name, value in (('HUMAN_REVIEW_STATE_DIR', str(self.home / '.human-review')),
                            ('HUMAN_REVIEW_COMPARE_ROOT', ''), ('HUMAN_REVIEW_PORT', '6790'),
                            ('HUMAN_REVIEW_BIND', '0.0.0.0')):
            with self.subTest(name=name):
                with self.assertRaises(walkr_phone.Refused):
                    walkr_phone.check_env(env | {name: value}, scratch)


if __name__ == '__main__':
    unittest.main()

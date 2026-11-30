"""Tests for the Travelr runner: retry on broken rules, failure handling, and runner lock."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVR = ROOT / 'packages/servr/skills/servr/scripts/servr'

FAKE_MODEL_SCRIPT = """import json
import os
from pathlib import Path
import sys
import time

state_dir = Path(os.environ['FAKE_MODEL_DIR'])
answers_path = state_dir / 'answers.json'
prompts_path = state_dir / 'prompts.json'
count_path = state_dir / 'calls.txt'

prompt = sys.stdin.read()
prompts = json.loads(prompts_path.read_text(encoding='utf-8')) if prompts_path.exists() else []
index = len(prompts)
prompts.append(prompt)
prompts_path.write_text(json.dumps(prompts), encoding='utf-8')
count_path.write_text(str(index + 1), encoding='utf-8')

started_path = os.environ.get('FAKE_MODEL_STARTED')
if started_path:
    Path(started_path).write_text('started\\n', encoding='utf-8')

wait_flag = os.environ.get('FAKE_MODEL_WAIT_FLAG')
if wait_flag:
    deadline = time.monotonic() + 20.0
    while Path(wait_flag).exists() and time.monotonic() < deadline:
        time.sleep(0.02)

answers = json.loads(answers_path.read_text(encoding='utf-8'))
answer = answers[index] if index < len(answers) else answers[-1]
sys.stdout.write(answer)
sys.stdout.flush()
"""


def _iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).strftime('%Y-%m-%dT%H:%M:%SZ')


def _session_job(session_key='workstation:pi:runner-sess-1', repo='demo-repo', ended_at=None):
    ts = ended_at or _iso_now()
    return {
        'schemaVersion': 1,
        'sessionKey': session_key,
        'repo': repo,
        'host': session_key.split(':', 1)[0],
        'endedAt': ts,
        'outcome': '**OUTCOME** Finished the runner setup',
        'events': [
            {'id': 'E1', 'type': 'owner', 'text': 'Build the Travelr runner module.'},
            {'id': 'E2', 'type': 'commit', 'text': 'Add runner loop and lock', 'ref': 'a1b2c3d'},
            {'id': 'E3', 'type': 'report', 'text': '**OUTCOME** Finished the runner setup'},
        ],
        'harness': 'pi',
        'createdAt': ts,
    }


def _valid_record(session_key='workstation:pi:runner-sess-1'):
    return {
        'schemaVersion': 1,
        'sessionKey': session_key,
        'kind': 'work',
        'outcome': 'Added the Travelr runner module',
        'workstreams': [
            {
                'ref': None,
                'newTitle': 'Travelr session runner',
                'newPurpose': 'Process queued session jobs into Travelr records',
                'stage': 'in progress',
                'stageEvidence': ['E2'],
                'milestone': 'Added runner loop and lock',
                'milestoneEvidence': ['E2'],
                'initiative': 'local-server',
                'issueLinks': [],
            },
        ],
        'nextStep': 'Verify runner failure paths',
    }


class TravelrRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='travelr-runner-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / 'home'
        self.home.mkdir(mode=0o700)
        self.model_dir = self.base / 'model'
        self.model_dir.mkdir(mode=0o700)
        self.fake_model = self.model_dir / 'fake_model.py'
        self.fake_model.write_text(FAKE_MODEL_SCRIPT, encoding='utf-8')
        self.travelr_dir = self.home / '.local' / 'state' / 'tenant-servr' / 'travelr'
        self.model_cmd = ' '.join(shlex.quote(part) for part in (sys.executable, '-B', str(self.fake_model)))
        self.env = {
            'HOME': str(self.home),
            'PATH': os.environ.get('PATH', ''),
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONIOENCODING': 'utf-8',
            'FAKE_MODEL_DIR': str(self.model_dir),
            'SERVR_TRAVELR_MODEL_COMMAND': self.model_cmd,
        }

    def set_answers(self, answers):
        (self.model_dir / 'answers.json').write_text(json.dumps(answers), encoding='utf-8')

    def call_count(self):
        path = self.model_dir / 'calls.txt'
        return int(path.read_text(encoding='utf-8').strip()) if path.exists() else 0

    def recorded_prompts(self):
        path = self.model_dir / 'prompts.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []

    def run_servr(self, *args, stdin_bytes=None, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, '-B', str(SERVR), *args],
            input=stdin_bytes,
            capture_output=True,
            env=env,
            timeout=60,
        )

    def put_job(self, job):
        done = self.run_servr(
            'travelr', 'put', '-',
            stdin_bytes=json.dumps(job).encode('utf-8'),
            extra_env={'SERVR_TRAVELR_NO_RUN': '1'},
        )
        self.assertEqual(0, done.returncode, done.stderr.decode('utf-8', 'replace'))
        self.assertEqual('stored', done.stdout.decode('utf-8').strip())

    def test_bad_answer_then_good_answer_retries_and_stores(self):
        session_key = 'workstation:pi:retry-ok-1'
        self.put_job(_session_job(session_key))

        bad_record = _valid_record(session_key)
        bad_record['outcome'] = 'one two three four five six seven eight nine ten eleven twelve thirteen'
        good_record = _valid_record(session_key)
        self.set_answers([json.dumps(bad_record), json.dumps(good_record)])

        done = self.run_servr('travelr', 'run')
        self.assertEqual(0, done.returncode, done.stderr.decode('utf-8', 'replace'))
        self.assertEqual(f'{session_key}\tstored after retry', done.stdout.decode('utf-8').strip())
        self.assertEqual(2, self.call_count())

        prompts = self.recorded_prompts()
        self.assertEqual(2, len(prompts))
        self.assertIn('Your last answer was rejected. Broken rules:', prompts[1])

        self.assertEqual([], list((self.travelr_dir / 'jobs').glob('*.json')))
        records = [json.loads(line) for line in (self.travelr_dir / 'records.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        self.assertEqual(1, len(records))
        self.assertEqual(session_key, records[0]['sessionKey'])
        page = json.loads((self.travelr_dir / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual(1, len(page['sessions']))
        self.assertEqual('ok', page['sessions'][0]['state'])

    def test_two_bad_answers_mark_failed_and_keep_store_clean(self):
        session_key = 'workstation:pi:bad-twice-1'
        self.put_job(_session_job(session_key))

        bad_record = _valid_record(session_key)
        bad_record['outcome'] = 'one two three four five six seven eight nine ten eleven twelve thirteen'
        self.set_answers([json.dumps(bad_record), 'not json at all'])

        done = self.run_servr('travelr', 'run')
        self.assertEqual(0, done.returncode, done.stderr.decode('utf-8', 'replace'))
        self.assertEqual(f'{session_key}\tfailed', done.stdout.decode('utf-8').strip())
        self.assertEqual(2, self.call_count())

        self.assertEqual([], list((self.travelr_dir / 'jobs').glob('*.json')))
        failed_jobs = list((self.travelr_dir / 'jobs' / 'failed').glob('*.json'))
        self.assertEqual(1, len(failed_jobs))

        records_path = self.travelr_dir / 'records.jsonl'
        self.assertFalse(records_path.exists())
        failed_lines = [json.loads(line) for line in (self.travelr_dir / 'failed.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        self.assertEqual(1, len(failed_lines))
        self.assertEqual(session_key, failed_lines[0]['sessionKey'])

        page = json.loads((self.travelr_dir / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual([], page['workstreams'])
        self.assertEqual(1, len(page['sessions']))
        self.assertEqual({
            'sessionKey': session_key,
            'repo': 'demo-repo',
            'host': 'workstation',
            'outcome': '',
            'state': 'update failed',
            'source': None,
        }, {k: page['sessions'][0][k] for k in ('sessionKey', 'repo', 'host', 'outcome', 'state', 'source')})

    def test_runner_lock_refuses_second_runner(self):
        session_key = 'workstation:pi:lock-test-1'
        self.put_job(_session_job(session_key))
        self.set_answers([json.dumps(_valid_record(session_key))])

        wait_flag = self.base / 'wait.flag'
        started_flag = self.base / 'started.flag'
        wait_flag.write_text('hold\n', encoding='utf-8')

        env1 = dict(self.env, FAKE_MODEL_WAIT_FLAG=str(wait_flag), FAKE_MODEL_STARTED=str(started_flag))
        proc1 = subprocess.Popen(
            [sys.executable, '-B', str(SERVR), 'travelr', 'run'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env1,
        )
        try:
            deadline = time.monotonic() + 15.0
            while not started_flag.exists() and proc1.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(started_flag.exists(), 'first runner did not reach fake model in time')

            second = self.run_servr('travelr', 'run')
            self.assertEqual(0, second.returncode, second.stderr.decode('utf-8', 'replace'))
            self.assertEqual('busy', second.stdout.decode('utf-8').strip())

            wait_flag.unlink()
            out1, err1 = proc1.communicate(timeout=20)
            self.assertEqual(0, proc1.returncode, err1.decode('utf-8', 'replace'))
            self.assertEqual(f'{session_key}\tstored', out1.decode('utf-8').strip())
        finally:
            if wait_flag.exists():
                wait_flag.unlink()
            if proc1.poll() is None:
                proc1.kill()
                proc1.wait(timeout=5)
            for pipe in (proc1.stdout, proc1.stderr):
                if pipe is not None:
                    pipe.close()

        self.assertEqual(1, self.call_count())
        records = [json.loads(line) for line in (self.travelr_dir / 'records.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        self.assertEqual(1, len(records))


if __name__ == '__main__':
    unittest.main()

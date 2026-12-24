"""Tests for the Travelr runner: retry on broken rules, failure handling, and runner lock."""
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / 'packages/servr/server'
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import travelr_runner as runner  # noqa: E402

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

    def _store_records(self, count):
        """Store `count` new workstreams through the runner and return the stdin of each model call."""
        answers = []
        for index in range(count):
            key = f'workstation:pi:stable-{index}'
            record = _valid_record(key)
            record['workstreams'][0]['newTitle'] = f'Stable thread {index}'
            answers.append(json.dumps(record))
        self.set_answers(answers)
        for index in range(count):
            self.put_job(_session_job(f'workstation:pi:stable-{index}', repo=f'repo-{index % 2}'))
            done = self.run_servr('travelr', 'run')
            self.assertEqual(0, done.returncode, done.stderr.decode('utf-8', 'replace'))
        return self.recorded_prompts()

    def test_repeated_prompt_part_is_identical_between_jobs_and_changes_go_to_the_session_part(self):
        prompts = self._store_records(4)
        parts = [prompt.split(runner.PROMPT_SEPARATOR) for prompt in prompts]
        self.assertEqual([2] * 4, [len(item) for item in parts])
        self.assertEqual(1, len({item[0] for item in parts}))
        last = json.loads(parts[3][1].partition('INPUT:\n')[2])
        self.assertEqual({'Stable thread 0', 'Stable thread 1', 'Stable thread 2'},
                         {item['title'] for item in last['changedWorkstreams']})
        self.assertEqual(['Stable thread 1'],
                         [item['title'] for item in last['changedWorkstreams'] if item['id'] in last['repoWorkstreamIds']])

    def test_extension_uses_the_same_separator_line(self):
        # A different value would send one message again, with no error and no reuse of the repeated part.
        source = runner.SPLIT_EXTENSION.read_text(encoding='utf-8')
        value = re.search(r'PROMPT_SEPARATOR = ("[^"]*");', source).group(1)
        self.assertEqual(runner.PROMPT_SEPARATOR, json.loads(value))

    @unittest.skipUnless(shutil.which('node'), 'needs node')
    def test_extension_splits_the_prompt_and_makes_the_start_stable(self):
        script = """
const on = {};
(await import(process.argv[1])).default({ on: (name, handler) => { on[name] = handler; } });
const user = (text) => ({ role: 'user', content: [{ type: 'text', text }] });
const texts = (messages) => on.context({ messages }).messages.map((message) => message.content[0].text);
const headers = { 'user-agent': 'pi/1', Accept: 'x' };
on.before_provider_headers({ headers });
console.log(JSON.stringify([texts([user(process.argv[2])]), texts([user('one part')]), headers,
  on.before_agent_start({ systemPrompt: 'ROLE\\n\\n<cwd>/tmp/random</cwd>' }).systemPrompt]));
"""
        result = subprocess.run(
            ['node', '--input-type=module', '-e', script, runner.SPLIT_EXTENSION.as_uri(), f'A{runner.PROMPT_SEPARATOR}B'],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([['A', 'B'], ['one part'], {'Accept': 'x', 'User-Agent': 'travelr'}, 'ROLE'], json.loads(result.stdout))

    def test_saved_list_is_renewed_when_outdated_or_broken(self):
        store = self.base / 'known-store'
        known = {f'w{i}': {'id': f'w{i}', 'stage': 'idea'} for i in range(runner.KNOWN_MAX_CHANGED + 1)}
        ids = list(known)
        initiatives = [{'id': 'local-server', 'name': 'Local server'}]
        first = runner.load_known(known, ids[:1], initiatives, store=store)
        # One change less than the limit keeps the saved list; the limit renews it.
        self.assertEqual(first, runner.load_known(known, ids[:-1], initiatives, store=store))
        renewed = runner.load_known(known, ids, initiatives, store=store)
        self.assertEqual(ids, [item['id'] for item in renewed['workstreams']])
        # An id that the store no longer knows must not stay in the prompt.
        fewer = {key: known[key] for key in ids[:3]}
        self.assertEqual(ids[:3], [w['id'] for w in runner.load_known(fewer, ids[:3], initiatives, store=store)['workstreams']])
        (store / runner.KNOWN_FILE).write_text('{broken', encoding='utf-8')
        self.assertEqual(ids[:2], [w['id'] for w in runner.load_known(known, ids[:2], initiatives, store=store)['workstreams']])

    def test_store_error_of_the_saved_list_stops_no_job(self):
        store = self.base / 'link-store'
        store.mkdir(mode=0o700)
        target = self.base / 'target.json'
        target.write_text('keep', encoding='utf-8')
        (store / runner.KNOWN_FILE).symlink_to(target)
        known = {'w1': {'id': 'w1'}}
        self.assertEqual([{'id': 'w1'}], runner.load_known(known, ['w1'], [], store=store)['workstreams'])
        self.assertEqual('keep', target.read_text(encoding='utf-8'))

    def test_default_command_uses_native_codex_and_reports_no_login(self):
        cmd = runner.build_pi_command(runner.load_runner_config({}))
        self.assertEqual('openai-codex/gpt-6-luna', cmd[cmd.index('--model') + 1])
        self.assertTrue('--no-extensions' in cmd or '-ne' in cmd)
        # The native route loads no provider extension: only the split extension of the runner itself.
        self.assertEqual([str(runner.SPLIT_EXTENSION)], [cmd[i + 1] for i, word in enumerate(cmd) if word in ('-e', '--extension')])
        self.assertTrue(runner.SPLIT_EXTENSION.is_file())

        session_key = 'workstation:pi:no-login-1'
        self.put_job(_session_job(session_key))
        queued_job = next((self.travelr_dir / 'jobs').glob('*.json'))
        agent_dir = self.base / 'empty-agent'
        agent_dir.mkdir(mode=0o700)
        canary = 'DIAG_CANARY_9911'
        fake_pi = self.model_dir / 'fake_nologin_pi.sh'
        fake_pi.write_text(
            f'#!/bin/sh\n'
            f'printf "No API key found for openai-codex.\\n\\nUse /login to log into a provider.\\n{canary}\\n" >&2\n'
            f'exit 1\n',
            encoding='utf-8',
        )
        fake_pi.chmod(0o755)
        cfg_dir = self.home / '.config' / 'tenant-servr'
        cfg_dir.mkdir(parents=True, mode=0o700)
        (cfg_dir / 'config.json').write_text(
            json.dumps({'travelr': {'piCommand': str(fake_pi), 'piAgentDir': str(agent_dir)}}),
            encoding='utf-8',
        )

        env = dict(self.env)
        env.pop('SERVR_TRAVELR_MODEL_COMMAND', None)
        done = subprocess.run(
            [sys.executable, '-B', str(SERVR), 'travelr', 'run'],
            capture_output=True,
            env=env,
            timeout=60,
        )
        self.assertEqual(3, done.returncode)
        stderr_text = done.stderr.decode('utf-8', 'replace')
        self.assertIn('openai-codex/gpt-6-luna', stderr_text)
        self.assertIn(str(agent_dir), stderr_text)
        self.assertNotIn(canary, stderr_text)
        self.assertTrue(queued_job.exists())
        self.assertFalse((self.travelr_dir / 'records.jsonl').exists())

    def test_model_call_carries_the_plain_language_line_unless_the_profile_turns_the_rules_off(self):
        agent_dir = self.base / 'rules-agent'
        settings = agent_dir / 'tenantext' / 'settings.json'
        settings.parent.mkdir(parents=True)

        def system_prompt(cfg):
            command = runner.build_pi_command(runner.load_runner_config({'travelr': cfg}))
            return command[command.index('--system-prompt') + 1]

        named = {'piAgentDir': str(agent_dir)}
        self.assertIn(runner.PLAIN_LANGUAGE_LINE, system_prompt(named))
        settings.write_text('{broken', encoding='utf-8')
        self.assertIn(runner.PLAIN_LANGUAGE_LINE, system_prompt(named))
        settings.write_text('{"rules": false}', encoding='utf-8')
        self.assertEqual(runner.SYSTEM_PROMPT, system_prompt(named))
        with mock.patch.dict(os.environ, {'PI_CODING_AGENT_DIR': str(agent_dir)}):
            self.assertEqual(runner.SYSTEM_PROMPT, system_prompt({}))

    def test_no_login_reported_across_4096_boundary_with_trailing_stderr(self):
        session_key = 'workstation:pi:late-no-login-1'
        self.put_job(_session_job(session_key))
        agent_dir = self.base / 'empty-agent-late'
        agent_dir.mkdir(mode=0o700)
        canary = 'LATE_STDERR_CANARY_452'
        base_prefix = ('diag-prefix\n' * 338) + canary + '\n'
        prefix = base_prefix + ('.' * (4089 - len(base_prefix))) + '\n'
        suffix = 'diag-suffix\n' * 420
        fake_pi = self.model_dir / 'fake_late_nologin_pi.py'
        fake_pi.write_text(
            f'#!{sys.executable}\n'
            f'import sys\n'
            f'sys.stderr.write({prefix!r})\n'
            f'sys.stderr.write("No API key found for openai-codex.\\nUse /login to log into a provider.\\n")\n'
            f'sys.stderr.write({suffix!r})\n'
            f'sys.exit(1)\n',
            encoding='utf-8',
        )
        fake_pi.chmod(0o755)
        cfg_dir = self.home / '.config' / 'tenant-servr'
        cfg_dir.mkdir(parents=True, mode=0o700)
        (cfg_dir / 'config.json').write_text(
            json.dumps({'travelr': {'piCommand': str(fake_pi), 'piAgentDir': str(agent_dir)}}),
            encoding='utf-8',
        )

        env = dict(self.env)
        env.pop('SERVR_TRAVELR_MODEL_COMMAND', None)
        done = subprocess.run(
            [sys.executable, '-B', str(SERVR), 'travelr', 'run'],
            capture_output=True,
            env=env,
            timeout=60,
        )
        self.assertEqual(3, done.returncode)
        stderr_text = done.stderr.decode('utf-8', 'replace')
        self.assertIn('no login', stderr_text.lower())
        self.assertNotIn(canary, stderr_text)

    def test_oversized_whitespace_prefix_answer_fails_validation_not_empty(self):
        session_key = 'workstation:pi:oversized-ws-1'
        self.put_job(_session_job(session_key))
        oversized_answer = (' ' * runner.MAX_ANSWER_BYTES) + 'x'
        self.set_answers([oversized_answer, oversized_answer])

        done = self.run_servr('travelr', 'run')
        self.assertEqual(0, done.returncode, done.stderr.decode('utf-8', 'replace'))
        self.assertEqual(f'{session_key}\tfailed', done.stdout.decode('utf-8').strip())
        self.assertEqual([], list((self.travelr_dir / 'jobs').glob('*.json')))
        failed_lines = [
            json.loads(line)
            for line in (self.travelr_dir / 'failed.jsonl').read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        self.assertEqual(1, len(failed_lines))
        self.assertTrue(any('exceeds' in rule.lower() for rule in failed_lines[0]['rules']))


if __name__ == '__main__':
    unittest.main()

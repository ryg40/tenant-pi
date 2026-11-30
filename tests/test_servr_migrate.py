"""`servr migrate` and the old names: the copy of the folders of an earlier kit version (the files of the server and the
store, with their modes; the old folders and the tokens of the hosted service stay; a target with other content, also
an empty file, or a target folder that is a link stops the run; a path to a file that is not copied stays; a second
run and --dry-run change nothing), the refusal while a server answers, --stop-old sends no signal without the proof of
the process, and no tracked file outside the allow list names the old feature."""
import contextlib
import http.server
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from tests.test_servr import ROOT, SERVR, free_port

OLD = 'tenant-artifacts'
SLUG = 'A' * 32


def tree(path):
    """{relative path: (kind, mode, bytes or link target)} of each entry below `path`, and `path` itself."""
    found = {}
    for entry in [Path(path), *sorted(Path(path).rglob('*'))]:
        info = os.lstat(entry)
        if stat.S_ISLNK(info.st_mode):
            value = ('link', None, os.readlink(entry))
        elif stat.S_ISDIR(info.st_mode):
            value = ('dir', stat.S_IMODE(info.st_mode), None)
        else:
            value = ('file', stat.S_IMODE(info.st_mode), entry.read_bytes())
        found[str(entry.relative_to(path))] = value
    return found


def write(path, text, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


class MigrateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='servr-migrate-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.config, self.state, self.data = (self.base / name for name in ('config', 'state', 'data'))
        (self.base / 'home').mkdir()
        self.env = {'HOME': str(self.base / 'home'), 'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1',
                    'XDG_CONFIG_HOME': str(self.config), 'XDG_STATE_HOME': str(self.state),
                    'XDG_DATA_HOME': str(self.data)}
        self.old = self.config / OLD
        self.port = free_port()
        write(self.old / 'config.json', json.dumps({'port': self.port, 'keyStore': 'bitwarden'}))
        write(self.old / 'admin-login.json', json.dumps({'version': 1, 'store': {
            'kind': 'bitwarden', 'name': OLD + ' admin (box)', 'uri': 'marker-uri', 'id': 'item-1'}}))
        write(self.old / 'memory-sources.json',
              json.dumps({'sources': [{'id': 'one', 'apiKeyFile': str(self.old / 'memory-secrets/one')}]}))
        write(self.old / 'memory-secrets/one', 'not-a-real-value\n')
        (self.old / 'memory-secrets').chmod(0o700)
        # The tokens of the hosted artifact service: no file of the server.
        write(self.old / 'report-edit-token', 'marker\n')
        (self.old / 'artifact-token').symlink_to('report-edit-token')
        write(self.state / OLD / 'server.json', json.dumps({'pid': 4242, 'port': self.port}))
        store = self.data / OLD / 'store'
        write(store / SLUG / 'source', '<p>x</p>\n')
        write(store / SLUG / 'meta.json', json.dumps({'slug': SLUG}), 0o640)
        (store / SLUG).chmod(0o750)
        self.before = {name: tree(self.base / name / OLD) for name in ('config', 'state', 'data')}

    def migrate(self, *args):
        return subprocess.run([sys.executable, str(SERVR), 'migrate', *args], env=self.env, text=True,
                              capture_output=True, timeout=60)

    def new_trees(self):
        return {path: tree(path) if path.exists() else None
                for path in (self.config / 'tenant-servr', self.state / 'tenant-servr', self.data / 'tenant-artifactr')}

    def assert_old_unchanged(self):
        self.assertEqual(self.before, {name: tree(self.base / name / OLD) for name in ('config', 'state', 'data')})

    def test_a_copy_keeps_the_modes_leaves_the_old_folders_and_a_second_run_changes_nothing(self):
        dry = self.migrate('--dry-run')
        self.assertEqual(0, dry.returncode, dry.stderr)
        self.assertEqual({path: None for path in self.new_trees()}, self.new_trees())
        done = self.migrate()
        self.assertEqual(0, done.returncode, done.stderr)
        self.assert_old_unchanged()
        new = self.config / 'tenant-servr'
        for name in ('admin-login.json', 'config.json', 'memory-secrets/one', 'memory-sources.json'):
            self.assertTrue((new / name).is_file(), name)
        # The tokens of the hosted artifact service are no file of the server.
        for name in ('report-edit-token', 'artifact-token'):
            self.assertFalse(os.path.lexists(new / name), name)
        self.assertEqual(self.before['data'], tree(self.data / 'tenant-artifactr'))
        for name in ('config.json', 'admin-login.json', 'memory-sources.json', 'memory-secrets/one', 'memory-secrets'):
            self.assertEqual(stat.S_IMODE((self.old / name).stat().st_mode), stat.S_IMODE((new / name).stat().st_mode),
                             name)
        self.assertEqual('tenant-servr admin (box)', json.loads((new / 'admin-login.json').read_text())['store']['name'])
        self.assertEqual(str(new / 'memory-secrets/one'),
                         json.loads((new / 'memory-sources.json').read_text())['sources'][0]['apiKeyFile'])
        self.assertTrue(any(line.startswith('owner:') and OLD + ' admin (box)' in line and 'tenant-servr admin (box)'
                            in line for line in done.stdout.splitlines()), done.stdout)
        self.assertFalse((self.state / 'tenant-servr').exists())
        after = self.new_trees()
        again = self.migrate()
        self.assertEqual(0, again.returncode, again.stderr)
        self.assertIn('already migrated', again.stdout)
        self.assertFalse([line for line in again.stdout.splitlines() if line.startswith('copied:')], again.stdout)
        self.assertEqual(after, self.new_trees())

    def test_a_target_with_other_content_stops_the_run_before_each_copy(self):
        write(self.config / 'tenant-servr/config.json', json.dumps({'port': 1}))
        trees = self.new_trees()
        for args in ((), ('--dry-run',)):
            done = self.migrate(*args)
            self.assertEqual(2, done.returncode, args)
            self.assertEqual(trees, self.new_trees(), args)
        self.assert_old_unchanged()

    def test_an_empty_target_file_after_an_eligible_item_stops_the_run_before_each_copy(self):
        empty = self.config / 'tenant-servr/memory-sources.json'
        write(empty, '')
        trees = self.new_trees()
        done = self.migrate()
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertTrue(any(line.startswith('refused:') and str(empty) in line for line in done.stdout.splitlines()),
                        done.stdout)
        # No other target is copied either.
        self.assertEqual(trees, self.new_trees())

    def test_a_target_folder_that_is_a_link_stops_the_run_and_nothing_is_written_behind_it(self):
        behind = self.base / 'behind'
        behind.mkdir()
        self.config.joinpath('tenant-servr').symlink_to(behind)
        done = self.migrate()
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertIn('refused:', done.stdout)
        self.assertEqual([], list(behind.iterdir()))
        self.assertFalse(os.path.lexists(self.data / 'tenant-artifactr'))

    def test_a_destination_root_inside_the_old_store_stops_the_run_before_each_copy(self):
        store = self.data / OLD / 'store'
        nested = store / 'config'
        write(nested / OLD / 'config.json', json.dumps({'port': self.port}))
        before_store = tree(store)
        self.env['XDG_CONFIG_HOME'] = str(nested)
        done = self.migrate()
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertTrue(any(line.startswith('refused:') and str(nested / 'tenant-servr') in line
                            for line in done.stdout.splitlines()), done.stdout)
        self.assertEqual(before_store, tree(store))
        self.assertFalse(os.path.lexists(self.data / 'tenant-artifactr'))

    def test_a_file_field_to_a_file_that_is_not_copied_keeps_the_old_path(self):
        token = self.old / 'report-edit-token'
        write(self.old / 'memory-sources.json', json.dumps({'sources': [
            {'id': 'one', 'apiKeyFile': str(self.old / 'memory-secrets/one')},
            {'id': 'two', 'type': 'okknow', 'credentialFile': str(token)}]}))
        done = self.migrate()
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        sources = {source['id']: source
                   for source in json.loads((self.config / 'tenant-servr/memory-sources.json').read_text())['sources']}
        self.assertEqual(str(self.config / 'tenant-servr/memory-secrets/one'), sources['one']['apiKeyFile'])
        self.assertEqual(str(token), sources['two']['credentialFile'])
        self.assertTrue(Path(sources['two']['credentialFile']).is_file())
        self.assertTrue(any(line.startswith('kept:') and 'credentialFile' in line for line in done.stdout.splitlines()),
                        done.stdout)

    def test_a_server_of_the_old_or_the_new_name_on_the_port_stops_the_run(self):
        for service, advice in ((OLD, 'servr migrate --stop-old'), ('tenant-servr', 'servr off')):
            with self.subTest(service=service):
                server = serve(health_handler(service))
                self.addCleanup(server.server_close)
                write(self.old / 'config.json', json.dumps({'port': server.server_address[1]}))
                done = self.migrate()
                server.shutdown()
                self.assertEqual(3, done.returncode, done.stdout + done.stderr)
                self.assertIn(advice, done.stderr)
                self.assertEqual({path: None for path in self.new_trees()}, self.new_trees())

    def test_stop_old_sends_no_signal_to_a_process_that_is_not_the_old_server_program(self):
        # The state file and the /healthz answer agree, but the OS command line does not run artifacts_server.py.
        server = serve(health_handler(OLD, os.getpid()))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        write(self.old / 'config.json', json.dumps({'port': port}))
        write(self.state / OLD / 'server.json', json.dumps({'pid': os.getpid(), 'port': port}))
        server_dir = str(ROOT / 'packages/servr/server')
        with mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import migrate as migrate_lib
        cases = (
            ('this test process', None),
            ('argument after another script', ([os.getuid()], ['python3', 'other.py', 'artifacts_server.py'], True)),
            # The `ps` text keeps no argument borders: also the plain start form is no proof.
            ('command line that is not exact', ([os.getuid()], ['python3', '-B', 'artifacts_server.py'], False)),
        )
        for label, facts in cases:
            with self.subTest(case=label), contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.dict(os.environ, self.env))
                kill = stack.enter_context(mock.patch.object(migrate_lib.os, 'kill'))
                if facts is not None:
                    stack.enter_context(mock.patch.object(migrate_lib, 'process_facts', return_value=facts))
                with self.assertRaises(migrate_lib.Stop) as stopped:
                    migrate_lib.migrate(stop_old_server=True)
                kill.assert_not_called()
                self.assertEqual(3, stopped.exception.code)
                self.assertEqual({path: None for path in self.new_trees()}, self.new_trees())

    @unittest.skipUnless(sys.platform == 'linux' and os.path.isdir('/proc/self'), 'requires Linux /proc')
    def test_process_facts_keeps_an_empty_option_value_so_python_script_finds_the_real_script(self):
        other = self.base / 'other.py'
        write(other, "import time\nprint('ready', flush=True)\ntime.sleep(60)\n")
        proc = subprocess.Popen([sys.executable, '-W', '', str(other), 'artifacts_server.py'],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def stop():
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            proc.stdout.close()
            proc.stderr.close()

        self.addCleanup(stop)
        if proc.stdout.readline().strip() != 'ready':
            proc.wait(timeout=5)
            self.fail(f'scratch process did not start: {proc.stderr.read()}')
        server_dir = str(ROOT / 'packages/servr/server')
        with mock.patch.object(sys, 'path', [server_dir] + sys.path):
            import migrate as migrate_lib
        facts = migrate_lib.process_facts(proc.pid)
        self.assertIsNotNone(facts)
        _, words, exact = facts
        self.assertTrue(exact)
        script = migrate_lib.python_script(words)
        self.assertIsNotNone(script)
        self.assertEqual('other.py', os.path.basename(script))


def serve(handler):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def health_handler(service, pid=4243):
    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({'status': 'ok', 'service': service, 'pid': pid, 'uid': os.getuid()}).encode()
            self.send_response(200 if self.path == '/healthz' else 404)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass
    return Health


# The names of the feature before the rename to servr and artifactr. The plain noun (an artifact, the artifacts of
# the store) is no old name.
OLD_NAMES = re.compile(
    r'tenant[-_]artifacts|x-tenant-artifacts|artifacts_(?:scan|ssh)_command|artifacts_(?:server|store)\b'
    r'|artifacts-(?:server|prompt|theme|cli)\b|artifactstheme|showartifactserver|packages/artifacts\b'
    r'|--artifacts\b|\bartifacts server\b|\bartifact server row\b|(?<![\w/])/artifacts(?:/archive)?\b'
    r'|\bartifacts (?:start|off|stop|status|events|walkr-url|login|setup|upload|list|open|archive|restore|delete'
    r'|retitle|retention|doctor|--json|--here)\b', re.IGNORECASE)
# The files that name the old names on purpose: the migration and its record, and other products of the word.
OLD_NAME_FILES = {
    'packages/servr/server/migrate.py',  # the old folders, the old service name and the old item names
    'tests/test_servr_migrate.py',  # this test
    'UPDATE.md',  # the steps of a host from the old names
    'GLOSSARY.md',  # the old name under Avoid
    'packages/servr/docs/events.md',  # the old field of version 1 of the contract
    'packages/walkr/CHANGELOG.md',  # the record of the rename
    'packages/tenantext/tracker/publish.py',  # the hosted artifact service, another product
    'packages/tenantext/skills/tracker-site/references/configuration.md',
    'packages/tenantext/skills/tracker-site/references/publication.md',
    'packages/tenantext/tracker/tests/test_publish.py',
    'packages/tenantext/tracker/tests/test_refresh.py',
    'packages/tenantext/tracker/tests/fixtures/pipeline_support.py',
}


class OldNameTests(unittest.TestCase):
    def test_no_tracked_file_outside_the_allow_list_names_the_old_feature(self):
        listed = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z'], capture_output=True, timeout=60)
        if listed.returncode:
            self.skipTest('no git checkout')
        found = []
        for name in listed.stdout.decode().split('\0'):
            path = ROOT / name
            if not name or name in OLD_NAME_FILES or not path.is_file() or path.is_symlink():
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except (UnicodeDecodeError, OSError):
                continue
            found += [f'{name}: {match.group(0)}' for match in OLD_NAMES.finditer(text)]
        self.assertEqual([], found)

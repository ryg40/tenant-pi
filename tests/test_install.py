"""Installer integration tests use disposable homes and a fake Pi executable."""
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from scripts import kit_inventory, pi_links

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'install.sh'
MANIFEST = json.loads((ROOT / 'config/manifest.json').read_text())
# The marker files of the kit edition (scripts/kit_inventory.py EDITION_MARKERS); the core edition has neither.
MARKERS = {harness: Path(path) for harness, path in kit_inventory.EDITION_MARKERS.items()}
# agy is in the full edition only, so the agy cases of the core edition skip.
HAS_AGY = (ROOT / MARKERS['agy']).is_file()
# The Claude Code plugins of the kit are in the full edition only: the core edition has no plugin step.
HAS_PLUGIN = (ROOT / MARKERS['claude']).is_file()
DECLARED_SKILL = next(item for component in MANIFEST['components'].values()
                      if component['source'] == {'kind': 'tree', 'path': 'packages/tenantext'}
                      for item in component['resources']['skills'])


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='install-test-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "home ' quoted space"
        self.home.mkdir()
        self.bin = self.base / "runtime ' bin"
        self.bin.mkdir()
        self.pi = self.bin / 'pi'
        self.pi.write_text('''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
p = Path(os.environ['PI_CODING_AGENT_DIR'])
if sys.argv[1:] == ['--version']:
    print(os.environ.get('FAKE_VERSION'))
with (p / 'calls.jsonl').open('a') as f:
    f.write(json.dumps({'args': sys.argv[1:], 'profile': str(p), 'parent': os.environ.get('PI_SESSION_ID'), 'session': os.environ.get('PI_CODING_AGENT_SESSION_DIR'), 'path': os.environ['PATH']}) + '\\n')
if sys.argv[1:2] == ['install'] and (failure := int(os.environ.get('FAKE_FAIL', '0'))):
    sys.exit(failure)
''')
        self.pi.chmod(0o700)
        self.profile = self.home / '.pi/profiles/demo'
        self.env = {'HOME': str(self.home), 'PATH': str(self.bin) + ':/usr/bin:/bin',
                    'PYTHONDONTWRITEBYTECODE': '1', 'PI_CODING_AGENT_DIR': '/ignored/suggestion',
                    'INSTALL_TEST_TTY': str(self.home / 'absent-tty')}

    def run_install(self, *args, env=None, script=SCRIPT):
        return subprocess.run(['sh', str(script), *args], env=self.env | (env or {}),
                              stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=20)

    def install(self, mode='new', shell='bash', modules='none', **kwargs):
        return self.run_install('--' + mode, 'demo', '--shell', shell, '--with', modules, '--yes', **kwargs)

    def success(self, result):
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def snapshot(self):
        return {str(p.relative_to(self.home)): (p.read_bytes() if p.is_file() else None)
                for p in self.home.rglob('*')}

    def interactive(self, answers, *args, script=SCRIPT):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        process = subprocess.Popen(['sh', str(script), *args], env=self.env | {'INSTALL_TEST_TTY': os.ttyname(slave)},
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        transcript = ''
        for prompt, answer in answers:
            deadline = time.monotonic() + 10
            while prompt not in transcript:
                if time.monotonic() > deadline:
                    process.kill()
                    self.fail('missing prompt: ' + prompt + ': ' + transcript)
                if select.select([master], [], [], .1)[0]:
                    transcript += os.read(master, 65536).decode()
            os.write(master, ((answer(transcript) if callable(answer) else answer) + '\n').encode())
            transcript = ''
        out, err = process.communicate(timeout=15)
        return subprocess.CompletedProcess(process.args, process.returncode, out, err)

    def test_interactive_upgrade_keeps_legacy_state_and_filters(self):
        self.profile.mkdir(parents=True)
        settings = {'packages': [{'source': '/old/kit/packages/tenantext', 'extensions': ['a.ts'], 'skills': []},
                                 'npm:own-package'], 'defaultModel': 'custom', 'unrelated': {'a': 2}}
        (self.profile / 'settings.json').write_text(json.dumps(settings))
        for name in ('auth.json', 'models.json', 'sessions/one', 'memory/one'):
            path = self.profile / name
            path.parent.mkdir(exist_ok=True)
            path.write_text('private custom bytes')
        before = self.snapshot()
        result = self.interactive([('Profile action', 'upgrade'), ('Name of upgrade', 'demo'),
                                   ('Shell', 'bash'), ('Optional modules', 'wiki'), ('DUMMIES', 'n'),
                                   ('Apply', 'yes')])
        self.success(result)
        # The report names the profile path and the startup file; its wording may change.
        for text in (str(self.profile), str(self.home / '.bashrc')):
            self.assertIn(text, result.stdout)
        current = json.loads((self.profile / 'settings.json').read_text())
        settings['packages'][0]['source'] = str(ROOT / 'packages/tenantext')
        # An upgrade adds the kit theme when the profile has no theme key.
        settings['theme'] = 'dark'
        self.assertEqual(settings, current)
        for path, data in before.items():
            if data is not None and not path.endswith('settings.json'):
                self.assertEqual(data, (self.home / path).read_bytes())
        self.assertEqual(['demo'], [p.name for p in self.profile.parent.iterdir()])
        self.assertTrue(list(self.profile.glob('settings.json.backup-*')))
        self.assertFalse((self.home / '.config').exists())
        calls = [json.loads(line) for line in (self.profile / 'calls.jsonl').read_text().splitlines()]
        self.assertEqual(['install', 'npm:' + MANIFEST['components']['wiki']['source']['spec']], calls[0]['args'])
        settings['packages'] = []
        original = json.dumps(settings) + '\n'
        (self.profile / 'settings.json').write_text(original)
        self.success(self.install(mode='upgrade'))
        self.assertIn(original, [p.read_text() for p in self.profile.glob('settings.json.backup-*')])

    def test_new_profile_gets_the_kit_theme(self):
        self.success(self.install(shell='none'))
        self.assertEqual('dark', json.loads((self.profile / 'settings.json').read_text())['theme'])

    def test_upgrade_keeps_a_theme_that_the_profile_has(self):
        self.profile.mkdir(parents=True)
        (self.profile / 'settings.json').write_text(json.dumps({'theme': 'light', 'packages': []}))
        result = self.install(mode='upgrade', shell='none')
        self.success(result)
        self.assertEqual('light', json.loads((self.profile / 'settings.json').read_text())['theme'])
        # The plan names the value of the profile in one line.
        self.assertEqual(1, sum(line.startswith('theme:') and '"light"' in line for line in result.stdout.splitlines()))

    def test_new_and_collision(self):
        result = self.install(shell='none')
        self.success(result)
        calls = [json.loads(line) for line in (self.profile / 'calls.jsonl').read_text().splitlines()]
        self.assertEqual([['install', 'npm:' + MANIFEST['components']['questions']['source']['spec']]],
                         [call['args'] for call in calls])
        self.assertEqual(str(self.profile), calls[0]['profile'])
        before = self.snapshot()
        self.assertEqual(2, self.install().returncode)
        self.assertEqual(before, self.snapshot())

    def test_optional_npm_modules_install_an_exact_version(self):
        # npm keeps the range of the profile for a spec without a version; an exact one replaces it.
        names = ('hermes', 'wiki')
        self.profile.mkdir(parents=True)
        self.success(self.install(mode='upgrade', shell='none', modules=','.join(names)))
        calls = [json.loads(line)['args'] for line in (self.profile / 'calls.jsonl').read_text().splitlines()]
        requested = {args[1] for args in calls if args[0] == 'install'}
        for name in names:
            spec = 'npm:' + MANIFEST['components'][name]['source']['spec']
            self.assertIn(spec, requested)
            self.assertRegex(spec, r'@\d+\.\d+\.\d+$')

    def adapter_profile(self):
        """A profile of the adapter: its package, -builtin:mcp, servers with tool overrides, a disabled server and one
        with a sign-in field that Pi does not have."""
        spec = 'npm:pi-mcp-adapter@7.0.1'
        self.profile.mkdir(parents=True)
        files = {
            'settings.json': json.dumps({'packages': [spec], 'extensions': ['-builtin:mcp', '-builtin:codemode',
                                                                            '-builtin:tool-search'],
                                         'own': {'kept': True}}, indent=4).encode(),
            'mcp-adapter.json': json.dumps({'mcpServers': {
                'direct': {'command': 'direct-server', 'directTools': True, 'lifecycle': 'lazy'},
                'some': {'command': 'some-server', 'directTools': ['one']},
                'off': {'command': 'off-server', 'disabled': True},
                'signin': {'url': 'http://127.0.0.1:9/mcp', 'bearerTokenEnv': 'marker-kept-private'},
            }}).encode(),
            'mcp-onboarding.json': b'{"piBuiltinMcpHandledVersion": "7.0.0"}\n',
        }
        for name, data in files.items():
            (self.profile / name).write_bytes(data)
        return spec, files

    def test_mcp_codemode_fresh_install_and_upgrade_give_codemode_entries(self):
        # A closed loopback port: the okknow wizard probe fails at once, and the kit entry is still written.
        origin = {'OKKNOW_ORIGIN': 'http://127.0.0.1:1'}
        self.success(self.install(shell='none', modules='okknow,mcp-codemode', env=origin))
        servers = json.loads((self.profile / 'mcp.json').read_text())['mcpServers']
        self.assertEqual({'okknow'}, set(servers))
        self.assertEqual('codemode', servers['okknow'].get('exposure'))
        # Even with no modules selected, an upgrade converts the servers and removes the adapter.
        shutil.move(str(self.profile), str(self.base / 'fresh-profile'))
        spec, _ = self.adapter_profile()
        self.success(self.install(mode='upgrade', shell='none', modules='none'))
        self.assertEqual({'direct', 'some', 'off', 'signin'},
                         set(json.loads((self.profile / 'mcp.json').read_text())['mcpServers']))
        settings = json.loads((self.profile / 'settings.json').read_text())
        self.assertNotIn(spec, settings['packages'])
        self.assertEqual(['-builtin:tool-search'], settings['extensions'])
        self.assertEqual({'kept': True}, settings['own'])
        # A switched profile is not switched again: no second backup, and mcp.json keeps its bytes.
        folders = set((self.profile / 'backups').iterdir())
        native = (self.profile / 'mcp.json').read_bytes()
        self.success(self.install(mode='upgrade', shell='none', modules='mcp-codemode'))
        self.assertEqual(folders, set((self.profile / 'backups').iterdir()))
        self.assertEqual(native, (self.profile / 'mcp.json').read_bytes())

    def test_mcp_codemode_removes_only_the_adapter_left_by_an_earlier_switch(self):
        # The old switch removed the settings entry but left the package. Isolate cleanup from the selected installs.
        name, version = 'pi-mcp-adapter', '7.0.1'
        questions = MANIFEST['components']['questions']['source']['spec']
        other, pin = questions.rsplit('@', 1)
        npm = self.profile / 'npm'
        modules = npm / 'node_modules'
        for package, number in ((name, version), (other, pin)):
            folder = modules / package
            folder.mkdir(parents=True)
            manifest = {'name': package, 'version': number, 'pi': {'extensions': ['index.ts']}}
            (folder / 'package.json').write_text(json.dumps(manifest))
            (folder / 'index.ts').write_text('kept')
        (self.profile / 'settings.json').write_text(json.dumps({'packages': ['npm:' + questions]}))
        root = {'dependencies': {name: version, other: pin}}
        (npm / 'package.json').write_text(json.dumps(root))
        locked = {'node_modules/' + name: {'version': version}, 'node_modules/' + other: {'version': 'older'}}
        (npm / 'package-lock.json').write_text(json.dumps({'lockfileVersion': 3, 'packages': {'': root, **locked}}))
        (modules / '.package-lock.json').write_text(json.dumps({'lockfileVersion': 3, 'packages': locked}))
        self.success(self.install(mode='upgrade', shell='none', modules='mcp-codemode',
                                  env={'INSTALL_SKIP_PACKAGES': '1'}))
        self.assertEqual({other: pin}, json.loads((npm / 'package.json').read_text())['dependencies'])
        for path in (npm / 'package-lock.json', modules / '.package-lock.json'):
            entries = json.loads(path.read_text())['packages']
            self.assertNotIn('node_modules/' + name, entries)
            self.assertEqual({'version': 'older'}, entries['node_modules/' + other])
        self.assertEqual('kept', (modules / other / 'index.ts').read_text())
        self.assertFalse((modules / name).exists())

    def test_mcp_codemode_keeps_an_unidentified_adapter_folder(self):
        npm = self.profile / 'npm'
        folder = npm / 'node_modules' / 'pi-mcp-adapter'
        folder.mkdir(parents=True)
        (folder / 'own').write_text('kept')
        (npm / 'package-lock.json').write_text(json.dumps({'lockfileVersion': 3, 'packages': {'': {}}}))
        (self.profile / 'settings.json').write_text('{}')
        self.success(self.install(mode='upgrade', shell='none', modules='mcp-codemode',
                                  env={'INSTALL_SKIP_PACKAGES': '1'}))
        self.assertEqual('kept', (folder / 'own').read_text())

    def test_mcp_codemode_backs_up_first_and_a_conflict_leaves_the_profile(self):
        _, files = self.adapter_profile()
        (self.profile / 'mcp.json').write_bytes(b'{"mcpServers": {}}\n')
        before = self.snapshot()
        self.assertNotEqual(0, self.install(mode='upgrade', shell='none', modules='wiki').returncode)
        self.assertEqual(before, self.snapshot())
        shutil.move(str(self.profile / 'mcp.json'), str(self.base / 'own-mcp.json'))
        self.success(self.install(mode='upgrade', shell='none', modules='mcp-codemode'))
        folder = next((self.profile / 'backups').iterdir())
        self.assertEqual(0o700, stat.S_IMODE(folder.stat().st_mode))
        for name, data in files.items():
            self.assertEqual(data, (folder / name).read_bytes())
            self.assertEqual(0o600, stat.S_IMODE((folder / name).stat().st_mode))

    def test_upgrade_preserves_the_profile_if_conversion_would_lose_a_kit_server(self):
        self.adapter_profile()
        path = self.profile / 'mcp-adapter.json'
        data = json.loads(path.read_text())
        server = {'command': 'proxy', 'includeTools': ['read']}
        data['mcpServers']['aws-mcp'] = server
        path.write_text(json.dumps(data))
        record = {'mcp': {'mcp-adapter.json': server}}
        (self.profile / 'kit-aws.json').write_text(json.dumps(record))
        before = self.snapshot()
        self.assertNotEqual(0, self.install(mode='upgrade', shell='none', modules='none').returncode)
        self.assertEqual(before, self.snapshot())

    def test_mcp_codemode_restore_gives_back_the_adapter_profile(self):
        spec, files = self.adapter_profile()
        self.success(self.install(mode='upgrade', shell='none', modules='mcp-codemode'))
        folder = next((self.profile / 'backups').iterdir())
        done = subprocess.run(['python3', str(ROOT / 'scripts/mcp_to_native.py'), '--restore', str(folder)],
                              env=self.env, text=True, capture_output=True, timeout=20)
        self.assertEqual(0, done.returncode, done.stderr)
        for name, data in files.items():
            self.assertEqual(data, (self.profile / name).read_bytes())
        # The new native file is in the backup folder, so the adapter does not import it.
        self.assertFalse(os.path.lexists(self.profile / 'mcp.json'))
        settings = json.loads((self.profile / 'settings.json').read_text())
        self.assertIn(spec, settings['packages'])
        self.assertIn('-builtin:mcp', settings['extensions'])
        self.assertNotIn('defaultTools', settings)

    def test_bash_alias_launcher_forwarding_and_repeat(self):
        rc = self.home / '.bashrc'
        rc.write_bytes(b'# own content\r\n# OWN=kept\r\n')
        self.success(self.install())
        self.assertEqual(0o700, stat.S_IMODE(self.profile.stat().st_mode))
        self.assertEqual(0o600, stat.S_IMODE((self.profile / 'settings.json').stat().st_mode))
        with rc.open('ab') as stream:
            stream.write(b'# after block\r\n')
        self.success(self.install(mode='upgrade'))
        self.assertIn(b'# after block\r\n', rc.read_bytes())
        self.assertEqual(1, rc.read_text().count('# >>> tenant-pi demo >>>'))
        self.assertTrue(rc.read_bytes().startswith(b'# own content\r\n# OWN=kept\r\n'))
        self.assertTrue(list(self.home.glob('.bashrc.backup-*')))
        command = 'shopt -s expand_aliases\n. "$HOME/.bashrc"\ndemo "two words" "a\'b" "$(printf literal)"\n'
        result = subprocess.run(['bash', '--noprofile', '--norc', '-c', command],
                                env=self.env | {'PI_CODING_AGENT_SESSION_DIR': '/not/shared', 'PATH': '/usr/bin:/bin'},
                                capture_output=True, text=True)
        self.success(result)
        call = json.loads((self.profile / 'calls.jsonl').read_text().splitlines()[-1])
        self.assertEqual(['two words', "a'b", 'literal'], call['args'])
        self.assertEqual(str(self.profile), call['profile'])
        self.assertIsNone(call['session'])
        self.assertIn(str(self.bin), call['path'].split(os.pathsep))

    def test_shell_setup_backs_up_only_changed_files(self):
        rc = self.home / '.bashrc'
        original = b'# existing settings\r\n'
        rc.write_bytes(original)
        self.success(self.install())
        backups = set(self.home.glob('.bashrc.backup-*'))
        self.assertIn(original, [path.read_bytes() for path in backups])

        self.success(self.install(mode='upgrade'))
        self.assertEqual(backups, set(self.home.glob('.bashrc.backup-*')))
        self.assertFalse(list((self.home / '.local/bin').glob('*.backup-*')))

    def test_launcher_mode_repair_preserves_file(self):
        from scripts import kit_commands
        launcher = self.home / 'demo'
        launcher.write_bytes(b'original')
        launcher.chmod(0o644)
        inode = launcher.stat().st_ino

        kit_commands.apply({launcher: 'original'})

        self.assertEqual(inode, launcher.stat().st_ino)
        self.assertEqual(b'original', launcher.read_bytes())
        self.assertEqual(0o700, stat.S_IMODE(launcher.stat().st_mode))
        self.assertFalse(list(self.home.glob('demo.backup-*')))

    def test_default_commands_use_raw_pi_on_upgrade_and_nested_calls(self):
        self.success(self.install())
        local = self.home / '.local/bin'
        core = self.home / '.pi/core'
        self.assertFalse(core.exists())
        live = self.home / '.pi/agent'
        live.mkdir()
        (live / 'settings.json').symlink_to(self.profile / 'settings.json')
        shim = self.home / '.local/share/tenant-pi/shim/pi'
        shim.parent.mkdir()
        shim.write_text('#!/bin/sh\nexec "$HOME/.local/bin/demo" "$@"\n')
        shim.chmod(0o700)
        # A named launcher can itself be a link to an unmarked custom script.
        overlay = self.base / 'overlay'
        overlay.write_text('#!/bin/sh\necho called >> "$HOME/wrong-probe"\necho "$FAKE_VERSION"\n')
        overlay.chmod(0o700)
        (local / 'tenant-pi').symlink_to(overlay)
        chain = self.base / 'chain'
        chain.mkdir()
        (chain / 'pi').symlink_to(local / 'tenant-pi')
        env = self.env | {'PATH': f"{chain}:{shim.parent}:{local}:{self.env['PATH']}",
                          'PI_CODING_AGENT_DIR': str(self.profile), 'PI_CODING_AGENT_SESSION_DIR': '/other',
                          'PI_SESSION_ID': 'parent', 'FAKE_VERSION': MANIFEST['runtime']['piVersion']}
        for options in ([], ['--runtime', 'pi']):
            self.success(self.run_install('--upgrade', 'demo', '--shell', 'bash', '--with', 'none',
                                          '--yes', *options, env=env))
        self.assertEqual(local / 'demo', (local / 'pi').resolve())
        self.assertFalse((self.home / 'wrong-probe').exists())
        before = self.snapshot()
        for command in (local / 'demo', local / 'pi', local / 'pi-core', shim):
            result = self.run_install('--upgrade', 'demo', '--shell', 'bash', '--with', 'none',
                                      '--runtime', str(command), '--yes', env=env)
            self.assertEqual(2, result.returncode)
            self.assertEqual(before, self.snapshot())

        # Neither the probe nor the inventory can let a wrapper redirect the temporary directory.
        for script, args in (('check_runtime.py', []), ('kit_inventory.py', ['--kit', str(ROOT), '--profile',
                              str(self.profile), '--shell', 'bash', '--json'])):
            result = subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *args], env=env,
                                    capture_output=True, text=True, timeout=20)
            data = json.loads(result.stdout)
            if args:
                self.assertEqual({'keep'}, {i['plan'] for i in data['items'] if i['group'] == 'shell'})
                data = data['runtime']
            self.assertEqual('match', data['pi']['status'])
            self.assertEqual(before, self.snapshot())

        def last(directory):
            return json.loads((directory / 'calls.jsonl').read_text().splitlines()[-1])

        # The fake writes its log in the directory that real Pi creates on first use.
        core.mkdir()
        # The shell aliases must work even if the raw Pi directory wins on PATH.
        cmd = 'shopt -s expand_aliases\n. "$HOME/.bashrc"\npi "two words"\npi-core "raw words"\n'
        self.success(subprocess.run(['bash', '--norc', '-c', cmd], cwd=self.base, env=env | {'PATH': self.env['PATH']},
                                    text=True, capture_output=True, timeout=10))
        self.assertEqual(['two words'], last(self.profile)['args'])
        self.assertEqual(['raw words'], last(core)['args'])
        self.assertIsNone(last(core)['session'])
        self.assertIsNone(last(core)['parent'])
        nested = env | {'PATH': last(self.profile)['path'], 'PI_CODING_AGENT_DIR': str(core)}
        for command, directory in (('pi', self.profile), ('pi-core', core)):
            args = ['--agent-dir', 'a b', '--session-dir', 'c d', '--', "x'y", '']
            subprocess.run([command, *args], cwd=self.base, env=nested, check=True, timeout=10)
            self.assertEqual(args, last(directory)['args'])
            self.assertIsNone(last(directory)['session'])
        self.assertEqual(['settings.json'], os.listdir(live))
        self.assertEqual(['calls.jsonl'], os.listdir(core))

    def test_switch_default_and_rollback_after_failed_startup_write(self):
        from unittest.mock import patch
        from scripts import kit_commands
        self.success(self.install())
        local = self.home / '.local/bin'
        env = {'PATH': f"{local}:{self.env['PATH']}"}
        self.success(self.run_install('--new', 'company', '--shell', 'bash', '--with', 'none', '--yes', env=env))
        self.assertEqual(local / 'company', (local / 'pi').resolve())
        self.assertEqual(1, (self.home / '.bashrc').read_text().count('alias pi='))
        # No raw pi on PATH: use the absolute exec of the marked launcher.
        with patch.dict(os.environ, {'PATH': str(local)}):
            self.assertEqual(self.pi, kit_commands.runtime_path('pi', self.home, 'demo'))
        self.success(self.install(mode='upgrade', shell='none', env=env))
        self.assertEqual(local / 'company', (local / 'pi').resolve())
        # The plan reads PATH of this process: a pi-core of the host must not count as a conflict.
        self.enterContext(patch.dict(os.environ, {'PATH': env['PATH']}))
        _, changes, _, _ = kit_commands.plan(self.home, 'demo', 'bash', self.pi, named=True)
        original = {path: path.read_bytes() for path in changes}
        replace = os.replace

        def fail_startup(src, dst):
            if dst == self.home / '.bashrc':
                raise OSError('simulated write failure')
            replace(src, dst)

        with patch.object(os, 'replace', fail_startup), patch('builtins.print'), self.assertRaisesRegex(OSError, 'simulated'):
            kit_commands.apply(changes)
        self.assertEqual(local / 'company', (local / 'pi').resolve())
        self.assertEqual(original, {path: path.read_bytes() for path in changes})

    def test_shared_core_profile_refuses_before_writes(self):
        core = self.home / '.pi/core'
        core.mkdir(parents=True)
        self.profile.parent.mkdir()
        self.profile.symlink_to(core)
        launcher = self.home / '.local/bin/demo'
        launcher.parent.mkdir(parents=True)
        launcher.write_text('#!/bin/sh\nexit 0\n')
        launcher.chmod(0o700)
        before = self.snapshot()
        self.assertEqual(2, self.install(mode='upgrade', shell='none').returncode)
        self.assertEqual(before, self.snapshot())
        command = [sys.executable, str(ROOT / 'scripts/kit_commands.py'), '--shell', 'bash',
                   '--name', launcher.name, '--runtime', str(self.pi), '--apply']
        self.assertEqual(2, subprocess.run(command, env=self.env, capture_output=True, timeout=10).returncode)
        self.assertEqual(before, self.snapshot())

    def test_commands_only_preserves_a_custom_launcher(self):
        local = self.home / '.local/bin'
        local.mkdir(parents=True)
        launcher = local / 'tenant-pi'
        overlay = '#!/bin/sh\necho overlay "$@"\n'
        launcher.write_text(overlay)
        launcher.chmod(0o700)
        (local / 'pi').symlink_to(launcher.name)
        command = [sys.executable, str(ROOT / 'scripts/kit_commands.py'), '--shell', 'bash',
                   '--name', launcher.name, '--runtime', str(self.pi)]
        before = self.snapshot()
        subprocess.run(command, env=self.env, check=True, capture_output=True)
        self.assertEqual(before, self.snapshot())
        subprocess.run([*command, '--apply'], env=self.env, check=True, capture_output=True)
        self.assertEqual(overlay, launcher.read_text())
        self.assertEqual('overlay hello\n', subprocess.check_output([local / 'pi', 'hello'], env=self.env, text=True))
        self.assertFalse((self.home / '.pi').exists())

    def test_sourced_commands_survive_shell_setup(self):
        (self.home / 'personal').write_text("alias pi='echo personal'\npi-core() { echo custom; }\n")
        for shell in ('bash', 'zsh'):
            if not shutil.which(shell, path=self.env['PATH']):
                continue
            rc = self.home / ('.' + shell + 'rc')
            self.success(self.install(mode='upgrade' if self.profile.exists() else 'new', shell=shell))
            with rc.open('a') as stream:
                stream.write('. "$HOME/personal"\n')
            self.success(self.install(mode='upgrade', shell=shell))
            setup = 'shopt -s expand_aliases\n' if shell == 'bash' else ''
            args = ['bash', '--norc'] if shell == 'bash' else ['zsh', '-f']
            command = setup + f'. "$HOME/{rc.name}"\n. "$HOME/{rc.name}"\n' + "eval 'pi; pi-core'"
            result = subprocess.check_output([*args, '-c', command], env=self.env, text=True, timeout=10)
            self.assertEqual('personal\ncustom\n', result)

    def test_approved_named_alias_survives_upgrade_but_not_a_new_conflict(self):
        rc = self.home / '.bashrc'
        rc.write_text('. "$HOME/personal"\n')
        (self.home / 'personal').write_text('alias demo="echo personal"\n')
        self.success(self.run_install('--new', 'demo', '--shell', 'bash', '--with', 'none', '--yes', '--replace-alias'))
        for stage in ('initial', 'repeat'):
            if stage == 'repeat':
                self.success(self.install(mode='upgrade'))
            inventory = subprocess.check_output([sys.executable, str(ROOT / 'scripts/kit_inventory.py'),
                                                 '--profile', str(self.profile), '--shell', 'bash', '--json'], env=self.env)
            self.assertEqual({'keep'}, {i['plan'] for i in json.loads(inventory)['items'] if i['group'] == 'shell'})
            command = f'shopt -s expand_aliases\n. "$HOME/.bashrc"\ndemo {stage}\n'
            subprocess.run(['bash', '--norc', '-c', command], env=self.env, check=True, capture_output=True)
            call = json.loads((self.profile / 'calls.jsonl').read_text().splitlines()[-1])
            self.assertEqual([stage], call['args'])
        with rc.open('a') as stream:
            stream.write('alias demo=another\n')
        before = self.snapshot()
        self.assertEqual(2, self.install(mode='upgrade').returncode)
        self.assertEqual(before, self.snapshot())

    def test_ambiguous_default_link_refuses_before_writes(self):
        local = self.home / '.local/bin'
        local.mkdir(parents=True)
        child = self.base / 'elsewhere/child'
        child.mkdir(parents=True)
        (child.parent / 'demo').write_text('unrelated')
        (local / 'jump').symlink_to(child)
        (local / 'pi').symlink_to('jump/../demo')
        before = self.snapshot()
        self.assertEqual(2, self.install().returncode)
        self.assertEqual(before, self.snapshot())

    def test_default_conflicts_refuse_before_writes(self):
        local = self.home / '.local/bin'
        local.mkdir(parents=True)
        for name in ('pi', 'pi-core'):
            for path, content in ((local / name, 'unrelated'), (self.home / '.bashrc', 'alias ' + name + '=other\n'),
                                  (self.home / '.bashrc', 'alias \\\n  ' + name + '=other\n')):
                path.write_text(content)
                before = self.snapshot()
                result = self.run_install('--new', 'demo', '--shell', 'bash', '--with', 'none', '--yes', '--replace-alias')
                self.assertEqual(2, result.returncode)
                self.assertEqual(before, self.snapshot())
                path.unlink()

    def test_launcher_execs_the_selected_runtime_and_a_repeat_switches_it(self):
        other = self.base / 'own runtime'
        other.write_text(self.pi.read_text().replace("'args'", "'own': True, 'args'"))
        other.chmod(0o700)
        launcher = self.home / '.local/bin/demo'

        launch_cwd = self.base / 'empty-launch-cwd'
        launch_cwd.mkdir()

        def launched():
            subprocess.run([str(launcher), 'x'], cwd=launch_cwd, env=self.env, check=True)
            return json.loads((self.profile / 'calls.jsonl').read_text().splitlines()[-1])

        self.success(self.run_install('--new', 'demo', '--shell', 'bash', '--with', 'none', '--yes', '--runtime', str(other)))
        self.assertTrue(launched().get('own'))
        exec_line = [line for line in launcher.read_text().splitlines() if line.startswith('exec ')]
        self.assertEqual(str(other), shlex.split(exec_line[0])[1])
        # An upgrade without the option keeps the runtime; one with the option switches it.
        self.success(self.install(mode='upgrade'))
        self.assertTrue(launched().get('own'))
        self.success(self.run_install('--upgrade', 'demo', '--shell', 'bash', '--with', 'none', '--yes', '--runtime', 'pi'))
        call = launched()
        self.assertNotIn('own', call)
        self.assertEqual(['x'], call['args'])
        # The retired name pi-bolt is no runtime choice any more; the refusal leaves the launcher as it was.
        before = launcher.read_bytes()
        self.assertEqual(2, self.run_install('--upgrade', 'demo', '--shell', 'bash', '--with', 'none', '--yes',
                                             '--runtime', 'pi-bolt').returncode)
        self.assertEqual(before, launcher.read_bytes())

    def launch(self, *args):
        cwd = self.base / 'launch-cwd'
        cwd.mkdir(exist_ok=True)
        return subprocess.run([str(self.home / '.local/bin/demo'), *args], cwd=cwd, env=self.env,
                              stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=20)

    def test_launcher_loads_the_herdr_chat_extension_only_in_its_terminal(self):
        self.success(self.install())
        launcher = self.home / '.local/bin/demo'
        extension = self.home / '.config/herdr-app/mods/chat-pane/pi-session.js'
        extension.parent.mkdir(parents=True)
        extension.touch()
        app_home = self.base / "custom app ' home"
        custom = app_home / 'mods/chat-pane/pi-session.js'
        custom.parent.mkdir(parents=True)
        custom.symlink_to(extension)
        terminal = {'HC_TERMINAL_ID': 'test-terminal'}
        prompt = ['two words']
        added = ['--extension', str(extension), *prompt]
        cases = [
            (terminal, prompt, added),
            (terminal, added, added),
            (terminal, ['-e', str(custom), *prompt], ['-e', str(custom), *prompt]),
            (terminal, ['--', *added], ['--extension', str(extension), '--', *added]),
            (terminal | {'HERDR_APP_HOME': str(app_home)}, prompt, ['--extension', str(custom), *prompt]),
            (terminal | {'HERDR_APP_HOME': str(self.base / 'missing')}, prompt, prompt),
            ({}, prompt, prompt),
            ({'HC_TERMINAL_ID': ''}, prompt, prompt),
        ]
        for args in (['--help'], ['--version'], ['--list-models', 'sample'], ['install', 'sample']):
            cases.append((terminal, args, args))
        calls = self.profile / 'calls.jsonl'
        for env, args, expected in cases:
            with self.subTest(env=env, args=args):
                subprocess.run([str(launcher), *args], cwd=self.base, env=self.env | env,
                               capture_output=True, check=True, timeout=20)
                self.assertEqual(expected, json.loads(calls.read_text().splitlines()[-1])['args'])

    def test_launcher_help_prints_the_kit_part_and_then_the_help_of_the_runtime(self):
        self.success(self.install())
        result = self.launch('--help')
        self.success(result)
        for item in ('demo', str(ROOT), 'pi', '--setup', 'account'):
            self.assertIn(item, result.stdout)
        call = json.loads((self.profile / 'calls.jsonl').read_text().splitlines()[-1])
        self.assertEqual(['--help'], call['args'])

    def test_launcher_setup_runs_an_upgrade_of_the_profile_and_starts_no_runtime(self):
        self.success(self.install())
        before = self.snapshot()
        result = self.launch('--setup', '--shell', 'zsh', '--with', 'none', '--dry-run')
        self.success(result)
        # Only an upgrade lists the known profiles; a dry run writes nothing, and no runtime call reaches the profile.
        self.assertTrue(result.stdout.startswith('Known profiles:\n  demo: '), result.stdout)
        self.assertIn('dry run: no file was written', result.stdout)
        # The --shell of the user wins over the shell of the install.
        self.assertIn('startup: ' + str(self.home / '.zshrc'), result.stdout.splitlines())

        self.command('node', 'printf "%s\\n" "$PI_CODING_AGENT_DIR" "$@"\n')
        args = ['login', 'codex', '2', '--no-browser']
        result = self.launch('account', *args)
        self.success(result)
        self.assertEqual([str(self.profile), str(ROOT / 'packages/tenantext/scripts/account.mjs'),
                          str(self.pi), 'demo', *args], result.stdout.splitlines())
        self.assertEqual(before, self.snapshot())

    def test_launcher_setup_passes_the_shell_of_the_install_without_a_terminal(self):
        self.success(self.install())
        result = self.launch('--setup', '--with', 'none', '--dry-run')
        self.success(result)
        self.assertTrue(result.stdout.startswith('Known profiles:\n  demo: '), result.stdout)
        self.assertIn('startup: ' + str(self.home / '.bashrc'), result.stdout.splitlines())
        self.assertIn('dry run: no file was written', result.stdout)

    def test_an_upgrade_rewrites_a_launcher_from_before_the_launcher_options(self):
        launcher = self.home / '.local/bin/demo'

        def plan():
            done = subprocess.run([sys.executable, str(ROOT / 'scripts/kit_inventory.py'), '--kit', str(ROOT),
                                   '--profile', str(self.profile), '--name', 'demo', '--shell', 'bash', '--json'],
                                  env=self.env, text=True, capture_output=True, timeout=60)
            self.assertEqual(0, done.returncode, done.stderr)
            return next(item['plan'] for item in json.loads(done.stdout)['items'] if item['name'] == 'launcher')

        self.success(self.install())
        self.assertEqual('keep', plan())
        lines = launcher.read_text().splitlines(keepends=True)
        start = lines.index('case ${1-} in\n')
        launcher.write_text(''.join(lines[:start] + lines[lines.index('esac\n') + 1:]))
        self.assertEqual('upgrade', plan())
        launcher.write_text(''.join(line for line in lines if 'account.mjs' not in line))
        self.assertEqual('upgrade', plan())
        # The launcher of the first --setup form passes no shell.
        older = [line.replace(' --shell bash "$@" ;;', ' "$@" ;;') for line in lines if not line.startswith('    for arg ')]
        self.assertNotEqual(lines, older)
        launcher.write_text(''.join(older))
        self.assertEqual('upgrade', plan())
        self.success(self.install(mode='upgrade'))
        self.assertEqual(lines, launcher.read_text().splitlines(keepends=True))
        self.assertEqual('keep', plan())

    def test_zsh_and_zdotdir(self):
        for directory in (self.home, self.home / "zsh ' space"):
            with self.subTest(directory=directory):
                env = {'ZDOTDIR': str(directory)}
                result = self.install(mode='upgrade' if self.profile.exists() else 'new', shell='zsh', env=env)
                self.success(result)
                rc = directory / '.zshrc'
                for name in ('demo', 'pi', 'pi-core'):
                    self.assertIn('alias ' + name + '=', rc.read_text())
                self.assertIn(str(rc), result.stdout)
                self.assertFalse((self.home / '.bashrc').exists())
                if shutil.which('zsh'):
                    result = subprocess.run(['zsh', '-f', '-c', '. "$ZDOTDIR/.zshrc"\neval \'demo "zsh words"\''],
                                            env=self.env | env, capture_output=True, text=True)
                    self.success(result)

    def test_missing_choices_and_cancellation_write_nothing(self):
        for args in ((), ('--new', 'demo'), ('--new', 'demo', '--shell', 'none'),
                     ('--new', 'demo', '--shell', 'none', '--with', 'none')):
            self.assertEqual(2, self.run_install(*args).returncode)
            self.assertEqual({}, self.snapshot())
        result = self.interactive([('Apply', 'no')], '--new', 'demo', '--shell', 'bash', '--with', 'none')
        self.assertEqual(2, result.returncode)
        self.assertEqual({}, self.snapshot())

    def test_a_short_answer_is_a_yes_and_an_unknown_answer_asks_again(self):
        # The answers wait in the terminal queue, so the test names no question. The run asks one yes or no question.
        def run(*answers):
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            os.write(master, ''.join(answer + '\n' for answer in answers).encode())
            return subprocess.run(['sh', str(SCRIPT), '--new', 'demo', '--shell', 'none', '--with', 'none'],
                                  env=self.env | {'INSTALL_TEST_TTY': os.ttyname(slave)}, stdin=subprocess.DEVNULL,
                                  text=True, capture_output=True, timeout=20)
        # An unknown answer is no yes: the no after it cancels.
        self.assertEqual(2, run('maybe', 'N').returncode)
        self.assertEqual({}, self.snapshot())
        # An unknown answer is no no: the short yes after it applies.
        self.success(run('maybe', 'Y'))
        self.assertTrue(self.profile.is_dir())

    def test_invalid_names(self):
        for name in ('', 'pi', 'pi-core', 'Upper', '-x', 'a_b', '../x', 'a' * 33, 'a;touch pwn', 'a\nb'):
            with self.subTest(name=name):
                result = self.run_install('--new', name, '--shell', 'bash', '--with', 'none', '--yes')
                self.assertEqual(2, result.returncode)
                self.assertEqual({}, self.snapshot())

    def test_conflicts_need_separate_approval(self):
        for content in ('alias demo=elsewhere\n', 'demo() { :; }\n', 'function demo { :; }\n',
                        'alias other=true demo=old-command\n', 'alias -- demo=old-command\n',
                        'alias demo="unterminated\n'):
            (self.home / '.bashrc').write_text(content)
            before = self.snapshot()
            self.assertEqual(2, self.install().returncode)
            self.assertEqual(before, self.snapshot())
        other = self.bin / 'tenant-pi'
        other.write_text('#!/bin/sh\nexit 0\n')
        other.chmod(0o700)
        (self.home / '.bashrc').write_text('alias tenant-pi=elsewhere\n')
        before = self.snapshot()
        result = self.run_install('--new', 'tenant-pi', '--shell', 'bash', '--with', 'none', '--yes')
        self.assertEqual(2, result.returncode)
        self.assertEqual(before, self.snapshot())

        command = self.bin / 'demo'
        command.write_text('#!/bin/sh\n')
        command.chmod(0o700)
        self.assertEqual(2, self.install().returncode)
        self.assertEqual(before, self.snapshot())
        command.chmod(0o600)
        launcher = self.home / '.local/bin/demo'
        launcher.parent.mkdir(parents=True, exist_ok=True)
        launcher.write_text('own launcher')
        before = self.snapshot()
        self.assertEqual(2, self.install().returncode)
        self.assertEqual(before, self.snapshot())

        self.success(self.run_install('--new', 'demo', '--shell', 'bash', '--with', 'none', '--yes', '--replace-alias'))

    def test_failed_module_keeps_old_alias_and_launcher(self):
        self.success(self.install())
        rc = (self.home / '.bashrc').read_bytes()
        launch = (self.home / '.local/bin/demo').read_bytes()
        result = self.install(mode='upgrade', modules='wiki', env={'FAKE_FAIL': '1'})
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(rc, (self.home / '.bashrc').read_bytes())
        self.assertEqual(launch, (self.home / '.local/bin/demo').read_bytes())

    def test_alias_failure_reported_separately(self):
        (self.home / '.local').write_text('not a directory')
        result = self.install()
        self.assertNotEqual(0, result.returncode)
        self.assertTrue((self.profile / 'settings.json').exists())
        self.assertFalse((self.home / '.bashrc').exists())

    def kit_copy(self, kit, *skills, core=False):
        (kit / 'config').mkdir(parents=True)
        shutil.copy(SCRIPT, kit / 'install.sh')
        for file in ('settings.example.json', 'models.example.json', 'manifest.json'):
            shutil.copy(ROOT / 'config' / file, kit / 'config' / file)
        # The AWS rows of each run: the plan, the skills entries and the aws-mcp step.
        (kit / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/kit_aws.py', kit / 'scripts/kit_aws.py')
        shutil.copy(ROOT / 'scripts/mcp_to_native.py', kit / 'scripts/mcp_to_native.py')
        shutil.copy(ROOT / 'scripts/kit_commands.py', kit / 'scripts/kit_commands.py')
        # The off record of the Configuratr page, which the Claude link step reads.
        shutil.copy(ROOT / 'scripts/kit_skills_off.py', kit / 'scripts/kit_skills_off.py')
        shutil.copy(ROOT / 'scripts/pi_links.py', kit / 'scripts/pi_links.py')
        for skill in skills:
            (kit / 'packages/tenantext' / skill).mkdir(parents=True)
            (kit / 'packages/tenantext' / skill / 'SKILL.md').write_text('skill')
        if HAS_PLUGIN and not core:
            # The marker that install.sh tests for the Claude Code steps of the full edition, and the plugin folder.
            (kit / MARKERS['claude']).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / MARKERS['claude'], kit / MARKERS['claude'])
            (kit / 'packages/tenantext/claude-code').mkdir(parents=True)
        return kit

    def herdr_kit(self, kit, core):
        # A kit copy with the herdr skill and the shared Pi commands; the full copy has the marker files of the edition.
        kit = self.kit_copy(kit, core=core)
        skill = kit / 'packages/tenantext/skills/herdr'
        shutil.copytree(ROOT / 'packages/tenantext/skills/herdr', skill,
                        ignore=shutil.ignore_patterns('tests', '__pycache__', *(p.name for p in MARKERS.values())),
                        dirs_exist_ok=True)
        shutil.copytree(ROOT / 'packages/tenantext/shared/commands', kit / 'packages/tenantext/shared/commands')
        if not core:
            for marker in MARKERS.values():
                if not (kit / marker).is_file():
                    (kit / marker).write_text('# marker\n')
        return kit

    def test_a_core_install_after_the_full_skill_installer_links_the_core_role_set(self):
        # Defect: the full skill installer links herdr-role-set through the installed skill path; the core root
        # installer read the link text, kept the link, and Start ran the full helper, which accepts claude labels.
        full, core = self.herdr_kit(self.base / 'full', False), self.herdr_kit(self.base / 'core', True)
        installed = self.home / '.agents/skills/herdr'
        subprocess.run(['bash', str(full / 'packages/tenantext/skills/herdr/install.sh')], env=self.env,
                       capture_output=True, check=True, timeout=20)
        cli = self.home / '.local/bin/herdr-role-set'
        self.assertEqual(full.resolve() / 'packages/tenantext/skills/herdr/scripts/role_set.py', cli.resolve())
        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      script=core / 'install.sh'))
        helper = cli.resolve()
        self.assertEqual(core.resolve() / 'packages/tenantext/skills/herdr/scripts/role_set.py', helper)
        self.assertEqual(helper.with_name('place.py'), (self.home / '.local/bin/herdr-place').resolve())
        # The CLI link changed, not the shared skill link.
        self.assertEqual(full.resolve() / 'packages/tenantext/skills/herdr', installed.resolve())
        payload = json.dumps({'version': 1, 'space': 'sp-demo', 'roles': {'worker': {'model': 'claude/opus'}}})
        refused = subprocess.run([sys.executable, '-B', '-c', 'import sys, role_set; role_set.validate_payload(sys.argv[1])',
                                  payload], cwd=helper.parent, env=self.env, capture_output=True, timeout=20)
        self.assertEqual(2, refused.returncode)

    def test_a_core_upgrade_keeps_a_user_link_at_a_lookalike_path(self):
        # Defect: the core took a link into a dotfiles tree with lookalike paths for a link of another kit and replaced it.
        core = self.herdr_kit(self.base / 'core', True)
        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      script=core / 'install.sh'))
        mine = self.home / 'dotfiles/packages/tenantext'
        links = {self.home / '.local/bin/herdr-role-set': mine / 'skills/herdr/scripts/role_set.py',
                 self.profile / 'prompts/handoff_coordinator.md': mine / 'skills/herdr/commands/handoff_coordinator.md',
                 self.profile / 'prompts/tenantext:spawn_agent.md': mine / 'shared/commands/spawn_agent.md'}
        for link, target in links.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('my custom command')
            link.unlink()
            link.symlink_to(target)
        self.success(self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      script=core / 'install.sh'))
        self.assertEqual({link: target for link, target in links.items()},
                         {link: Path(os.readlink(link)) for link in links})
        self.assertEqual({'my custom command'}, {target.read_text() for target in links.values()})

    def test_a_core_kit_with_leftover_folders_of_the_full_edition_calls_and_writes_nothing_of_them(self):
        # Defect: after a pull from the full edition, packages/tenantext/claude-code and packages/agy stay with an
        # ignored file, and install.sh took them for the full edition: it called claude and wrote below ~/.claude.
        kit = self.kit_copy(self.base / 'kit', DECLARED_SKILL, core=True)
        for leftover in ('packages/tenantext/claude-code/tsconfig.json', 'packages/agent-mail/claude-code/tsconfig.json',
                         'packages/agy/node_modules/.package-lock.json'):
            (kit / leftover).parent.mkdir(parents=True, exist_ok=True)
            (kit / leftover).write_text('{}')
        for name in ('claude', 'agy'):
            self.command(name, 'echo "$*" >> "$HOME/' + name + '-calls"\necho "[]"\n')
        (self.home / '.claude').mkdir()
        (self.home / '.gemini/config').mkdir(parents=True)
        before = {path: data for path, data in self.snapshot().items() if path.startswith(('.claude', '.gemini'))}
        # The options of the Claude Code parts are refused before the first write.
        clean = self.snapshot()
        for option in ('--claude-plugin', '--claude-aws'):
            self.assertEqual(2, self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes', option,
                                                 script=kit / 'install.sh').returncode)
        self.assertEqual(clean, self.snapshot())
        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      script=kit / 'install.sh'))
        self.assertEqual(2, self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'agy', '--yes',
                                             script=kit / 'install.sh').returncode)
        self.assertEqual(before, {path: data for path, data in self.snapshot().items()
                                  if path.startswith(('.claude', '.gemini'))})
        self.assertFalse((self.home / 'claude-calls').exists())
        self.assertFalse((self.home / 'agy-calls').exists())
        self.assertEqual({'agy', 'claude-code-plugin', 'claude-aws-plugins'}, kit_inventory.edition_absent(kit))

    def test_plain_questions_take_the_shown_default_shell_and_the_module_list_as_it_is_shown(self):
        self.env |= {'SHELL': '/bin/zsh', 'OKKNOW_ORIGIN': 'https://okknow.example.com'}

        def shown(question):
            return question[question.index('[') + 1:question.rindex(']')]
        result = self.interactive([('zsh)', ''), (']:', shown), ('desktop', 'yes'), ('DUMMIES', 'n')],
                                  '--new', 'demo', '--plain', '--dry-run')
        self.assertIn(str(self.home / '.zshrc'), result.stdout, result.stderr)
        self.success(result)

    def test_spaces_in_the_module_list_change_nothing_and_an_unknown_name_stops_before_the_next_question(self):
        plans = []
        for text in ('servr,walkr', ' servr , walkr '):
            for result in (self.run_install('--new', 'demo', '--shell', 'none', '--with', text, '--dry-run'),
                           self.interactive([('Optional modules', text), ('DUMMIES', 'n')], '--new', 'demo', '--shell',
                                            'none', '--plain', '--dry-run'),
                           self.run_install('--new', 'demo', '--shell', 'none', '--with', text, '--inventory')):
                self.success(result)
                plans.append(result.stdout)
        self.assertEqual(plans[:3], plans[3:])
        # No further answer: a run that asks one more question ends in a timeout here.
        for text in ('servr, nosuch', 'servr,', 'none,servr'):
            for result in (self.interactive([('Optional modules', text)], '--new', 'demo', '--shell', 'none', '--plain'),
                           self.interactive([], '--with', text, '--plain')):
                self.assertEqual(2, result.returncode, text)
        self.assertIn("'nosuch'", self.run_install('--with', 'servr, nosuch').stderr)
        self.assertFalse(self.profile.exists())

    def test_plain_and_yes_bypass_the_screen(self):
        # Stubs in a kit copy: the screen records its start outside HOME and aborts; the inventory and the catalog exist.
        kit = self.kit_copy(self.base / 'kit')
        (kit / 'scripts/kit_inventory.py').write_text('print("{}")\n')
        (kit / 'config/catalog.json').write_text('[]\n')
        calls = self.base / 'tui-calls'
        (kit / 'scripts/kit_tui.py').write_text('import sys\nopen(%r, "a").close()\nsys.exit(1)\n' % str(calls))

        def checksum():
            return hashlib.sha256(repr(sorted(self.snapshot().items())).encode()).hexdigest()
        # Without --plain and --yes, a terminal gets the screen; its abort cancels the run before a write.
        before = checksum()
        result = self.interactive([], '--new', 'demo', '--shell', 'none', script=kit / 'install.sh')
        self.assertEqual(2, result.returncode)
        self.assertTrue(calls.exists())
        self.assertEqual(before, checksum())
        calls.rename(self.base / 'tui-calls-first')
        result = self.interactive([('Optional modules', 'none'), ('DUMMIES', 'n'), ('Apply', 'no')],
                                  '--new', 'demo', '--shell', 'none', '--plain', script=kit / 'install.sh')
        self.assertEqual(2, result.returncode)
        result = self.interactive([('Optional modules', 'none'), ('DUMMIES', 'n')],
                                  '--new', 'demo', '--shell', 'none', '--yes', script=kit / 'install.sh')
        self.success(result)
        self.assertFalse(calls.exists())

    def test_clone_quoting_and_claude_links(self):
        kit = self.kit_copy(self.base / 'kit " quote & |', DECLARED_SKILL)
        (self.home / '.claude').mkdir()
        result = self.install(shell='none', script=kit / 'install.sh')
        self.success(result)
        settings = json.loads((self.profile / 'settings.json').read_text())
        self.assertEqual(str(kit / 'packages/tenantext'), settings['packages'][0])
        if not HAS_PLUGIN:
            # The core edition writes nothing below ~/.claude and names no Claude skill link.
            self.assertNotIn(str(self.home / '.claude/skills'), result.stdout)
            self.assertEqual([], os.listdir(self.home / '.claude'))
            return
        # The plan discloses the skill links: it names their folder.
        self.assertIn(str(self.home / '.claude/skills'), result.stdout)
        skill = kit / 'packages/tenantext' / DECLARED_SKILL
        self.assertEqual(skill, (self.home / '.claude/skills' / skill.name).resolve())

    @unittest.skipUnless(HAS_PLUGIN, 'no Claude Code part in this edition')
    def test_claude_links_skip_a_skill_that_the_manifest_does_not_declare(self):
        # A folder with a SKILL.md outside the published set, for example a draft in the clone, gets no link.
        kit = self.kit_copy(self.base / 'kit', DECLARED_SKILL, 'skills/draft-skill')
        (self.home / '.claude').mkdir()
        self.success(self.install(shell='none', script=kit / 'install.sh'))
        self.assertTrue((self.home / '.claude/skills' / Path(DECLARED_SKILL).name).is_symlink())
        self.assertFalse(os.path.lexists(self.home / '.claude/skills/draft-skill'))

    @unittest.skipUnless(HAS_AGY, 'no packages/agy in this edition')
    def test_a_skill_that_the_configuratr_page_turned_off_stays_off_after_a_reinstall(self):
        # Defect: install.sh or the agy installer of the full edition links again a skill that a Save of the Configuratr page turned off,
        # or a Save that turns it on again leaves it out of the next run.
        sys.dont_write_bytecode = True
        if str(ROOT / 'packages/servr/server') not in sys.path:
            sys.path.insert(0, str(ROOT / 'packages/servr/server'))
        import configuratr_skills
        skill = ROOT / 'packages/tenantext' / DECLARED_SKILL
        links = [self.home / '.claude/skills' / skill.name, self.home / '.gemini/config/skills' / skill.name]
        (self.home / '.claude').mkdir()
        (self.home / '.gemini/config').mkdir(parents=True)

        def save(on):
            body = {'changes': [{'skill': str(skill.relative_to(ROOT)), 'harness': harness, 'on': on}
                                for harness in ('claude', 'agy')],
                    'version': configuratr_skills.read(None, self.home)['version']}
            self.assertEqual([], configuratr_skills.save(None, body, self.home)['failed'])

        def reinstall():
            self.success(self.install(mode='upgrade', shell='none', modules='agy'))
            self.success(subprocess.run([sys.executable, str(ROOT / 'scripts/kit_agy.py'), 'apply', '--skill',
                                         str(skill)], env=self.env, capture_output=True, text=True, timeout=60))

        self.success(self.install(shell='none', modules='agy'))
        self.assertEqual([skill, skill], [link.resolve() for link in links])
        save(False)
        self.assertEqual([False, False], [os.path.lexists(link) for link in links])
        reinstall()
        self.assertEqual([False, False], [os.path.lexists(link) for link in links])
        save(True)
        # Save itself adds the links; without them, the next run must add them again.
        for link in links:
            link.unlink()
        reinstall()
        self.assertEqual([skill, skill], [link.resolve() for link in links])

    def command(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o700)

    def test_computer_use_on_another_platform_writes_nothing(self):
        self.command('uname', 'echo Darwin\n')
        self.assertEqual(2, self.install(modules='computer-use').returncode)
        self.assertEqual({}, self.snapshot())

    def test_computer_use_macos_on_another_platform_writes_nothing(self):
        self.command('uname', 'echo Linux\n')
        self.assertEqual(2, self.install(modules='computer-use-macos').returncode)
        self.assertEqual({}, self.snapshot())

    def install_all(self, platform):
        # A closed loopback port: the okknow wizard probe fails at once.
        self.command('uname', 'echo ' + platform + '\n')
        # agy ran for this user, but all leaves agy out: its folder stays empty.
        (self.home / '.gemini/config').mkdir(parents=True, exist_ok=True)
        # all selects walkr too: fake node and npm commands record the step.
        for name in ('node', 'npm'):
            self.command(name, 'echo "' + name + ' $*" >>"$HOME/walkr-calls"\n')
        self.success(self.install(shell='none', modules='all', env={'OKKNOW_ORIGIN': 'http://127.0.0.1:1'}))
        calls = [json.loads(line)['args'] for line in (self.profile / 'calls.jsonl').read_text().splitlines()]
        return {args[1] for args in calls if args[0] == 'install'}

    def test_all_means_the_modules_of_this_platform(self):
        requested = self.install_all('Linux')
        for name in ('wiki', 'hermes'):
            self.assertIn('npm:' + MANIFEST['components'][name]['source']['spec'], requested)
        # all leaves out memory-search: no package entry of the memory chain.
        packages = json.loads((self.profile / 'settings.json').read_text())['packages']
        self.assertNotIn(str(ROOT / 'packages/memory-chain'), packages)
        # all leaves out agent-mail: no package entry and no command copy.
        self.assertNotIn(str(ROOT / 'packages/agent-mail'), packages)
        self.assertFalse(os.path.lexists(self.home / '.local/share/tenant-pi/agent-mail'))
        # all leaves out confluence: no package entry and no wrapper link.
        self.assertNotIn(str(ROOT / 'packages/confluence'), packages)
        self.assertFalse(os.path.lexists(self.home / '.local/bin/confluence-kit'))
        self.assertIn('packages/walkr/src/setup.js', (self.home / 'walkr-calls').read_text())
        self.assertEqual([], os.listdir(self.home / '.gemini/config'))
        self.assertTrue((self.home / '.local/bin/okknow').is_symlink())
        self.assertTrue((self.home / '.local/bin/heliumpublic').is_symlink())
        self.assertIn('npm:' + MANIFEST['components']['computer-use']['source']['spec'], requested)
        self.assertNotIn('npm:' + MANIFEST['components']['computer-use-macos']['source']['spec'], requested)

    def test_all_on_macos_skips_desktop_packages_and_settings(self):
        requested = self.install_all('Darwin')
        for name in ('computer-use', 'computer-use-macos'):
            self.assertNotIn('npm:' + MANIFEST['components'][name]['source']['spec'], requested)
        self.assertFalse((self.profile / 'extensions/pi-computer-use.json').exists())

    def test_servr_links_the_two_clis_and_the_two_skills_and_writes_no_config(self):
        (self.home / '.claude').mkdir()
        self.success(self.install(shell='none', modules='servr'))
        package = ROOT / 'packages/servr'
        for name in ('servr', 'artifactr'):
            self.assertEqual((package / f'skills/{name}/scripts/{name}').resolve(),
                             (self.home / '.local/bin' / name).resolve())
            if HAS_PLUGIN:
                self.assertEqual((package / 'skills' / name).resolve(), (self.home / '.claude/skills' / name).resolve())
        self.assertFalse(os.path.lexists(self.home / '.config/tenant-servr'))
        packages = json.loads((self.profile / 'settings.json').read_text())['packages']
        self.assertIn(str(ROOT / 'packages/servr'), [entry.get('source') if isinstance(entry, dict) else entry
                                                     for entry in packages])
        # A repeat run changes no file; calls.jsonl is the log of the fake Pi.
        calls = str((self.profile / 'calls.jsonl').relative_to(self.home))
        before = self.snapshot()
        self.success(self.install(mode='upgrade', shell='none', modules='servr'))
        self.assertEqual({k: v for k, v in before.items() if k != calls},
                         {k: v for k, v in self.snapshot().items() if k != calls})

    @unittest.skipUnless(HAS_AGY, 'no packages/agy in this edition')
    def test_agy_without_agy_config_writes_nothing_for_agy_and_installs_the_rest(self):
        # agy never ran for this user: no ~/.gemini/config. The run skips agy with one line and finishes servr.
        result = self.install(shell='none', modules='servr,agy')
        self.success(result)
        self.assertFalse(os.path.lexists(self.home / '.gemini'))
        self.assertTrue((self.home / '.local/bin/servr').is_symlink())
        self.assertTrue((self.profile / 'settings.json').is_file())

    def test_agy_in_a_clone_without_packages_agy_is_refused_before_a_write(self):
        # The core edition has no agy marker: --with agy stops before any step, also when agy ran for this user and a
        # leftover agy installer script and package folder of the full edition are in the clone.
        kit = self.kit_copy(self.base / 'kit')
        ran = self.base / 'kit-agy-ran'
        (kit / 'scripts/kit_agy.py').write_text(f'import pathlib\npathlib.Path({str(ran)!r}).write_text("ran")\n')
        (kit / 'packages/agy').mkdir(parents=True)
        # ~/.gemini/config: agy ran for this user, the state in which the agy step would write below ~/.gemini.
        (self.home / '.gemini' / 'config').mkdir(parents=True)
        before = self.snapshot()
        result = self.install(shell='none', modules='servr,agy', script=kit / 'install.sh')
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        # The refusal, not a failure of the agy step: the agy installer script never ran.
        self.assertFalse(ran.exists())
        self.assertEqual(before, self.snapshot())
        written = [os.path.relpath(os.path.join(top, name), self.home / '.gemini')
                   for top, dirs, files in os.walk(self.home / '.gemini') for name in dirs + files]
        self.assertEqual(['config'], written)

    def test_memory_search_adds_the_package_of_the_memory_chain_only_when_chosen(self):
        def sources():
            packages = json.loads((self.profile / 'settings.json').read_text())['packages']
            return [entry.get('source') if isinstance(entry, dict) else entry for entry in packages]

        package = str(ROOT / 'packages/memory-chain')
        self.success(self.install(shell='none'))
        self.assertNotIn(package, sources())
        self.success(self.install(mode='upgrade', shell='none', modules='memory-search'))
        self.assertEqual(1, sources().count(package))

    def test_commandr_launcher_collision_is_refused_before_writes(self):
        before = self.snapshot()
        result = self.run_install('--new', 'commandr', '--shell', 'bash', '--with', 'commandr', '--yes')
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertEqual(before, self.snapshot())

    def test_commandr_install_and_upgrade_keep_the_mode_off_and_preserve_another_command(self):
        from unittest.mock import patch

        link = self.home / '.local/bin/commandr'
        component = MANIFEST['components']['commandr']
        command = ROOT / component['source']['path'] / component['resources']['commands'][0]
        # The installer makes the link, and replaces a link to another file of this clone and a broken link.
        for mode, before in (('new', None), ('upgrade', None), ('upgrade', ROOT / 'README.md'), ('upgrade', self.base / 'absent')):
            with self.subTest(mode=mode, before=before):
                link.unlink(missing_ok=True)
                if before:
                    link.symlink_to(before)
                self.success(self.install(mode=mode, shell='none', modules='commandr'))
                self.assertTrue(link.is_symlink() and link.samefile(command) and os.access(link, os.X_OK))
                self.assertFalse((self.home / '.local/state/commandr').exists())

        with self.subTest(command='doctor'):
            # Discover Node before switching to the scratch home. Only the command needs Node 24.
            with patch.object(sys, 'path', [str(ROOT / 'packages/servr/server'), *sys.path]):
                import app_build
            for override in dict.fromkeys((os.environ.get('COMMANDR_NODE', ''), '')):
                with patch.dict(os.environ, SERVR_NODE=override):
                    try:
                        node, _ = app_build.find_node24()
                        break
                    except app_build.BuildError:
                        continue
            else:
                self.skipTest('no Node 24 for commandr doctor')
            (self.bin / 'node').symlink_to(node.resolve())
            self.success(subprocess.run([link, 'doctor'], env=self.env | {'COMMANDR_MACHINE': 'local'},
                                        text=True, capture_output=True, timeout=10))

        link.unlink()
        self.command('commandr', 'exit 7\n')
        link.symlink_to(self.bin / 'commandr')
        self.success(self.install(mode='upgrade', shell='none', modules='commandr'))
        self.assertEqual(7, subprocess.run([link], env=self.env, timeout=10).returncode)

    def test_agent_mail_is_off_by_default_and_installs_with_its_flag(self):
        def sources():
            packages = json.loads((self.profile / 'settings.json').read_text())['packages']
            return [entry.get('source') if isinstance(entry, dict) else entry for entry in packages]

        package = ROOT / 'packages/agent-mail'
        copy = self.home / '.local/share/tenant-pi/agent-mail'
        link = self.home / '.local/bin/agent_mail.py'
        (self.home / '.claude').mkdir()
        self.command('claude', 'echo "$*" >> "$HOME/claude-calls"\necho "[]"\n')
        calls = self.home / 'claude-calls'
        # Off by default: no package entry, no command, no skill link and no plugin of the module.
        self.success(self.install(shell='none'))
        self.assertNotIn(str(package), sources())
        self.assertFalse(os.path.lexists(copy))
        self.assertFalse(os.path.lexists(link))
        self.assertFalse(os.path.lexists(self.home / '.claude/skills/agent-mail'))
        self.assertNotIn('agent-mail@agent-mail', calls.read_text() if calls.exists() else '')
        # --with agent-mail: the package, the command copy beside the kit Betterleaks rules, its link, the skill link
        # and the plugin with the hooks.
        self.success(self.install(mode='upgrade', shell='none', modules='agent-mail'))
        self.assertEqual(1, sources().count(str(package)))
        self.assertEqual((package / 'agent_mail.py').read_bytes(), (copy / 'agent_mail.py').read_bytes())
        self.assertEqual((ROOT / '.gitleaks.toml').read_bytes(), (copy / '.gitleaks.toml').read_bytes())
        self.assertEqual((copy / 'agent_mail.py').resolve(), link.resolve())
        if HAS_PLUGIN:
            self.assertEqual((package / 'skills/agent-mail').resolve(),
                             (self.home / '.claude/skills/agent-mail').resolve())
            self.assertIn('plugin marketplace add ' + str(package), calls.read_text())
            self.assertIn('plugin install agent-mail@agent-mail --scope user', calls.read_text())

    def test_with_confluence_installs_the_package_and_the_two_links(self):
        package = ROOT / 'packages/confluence'
        link = self.home / '.local/bin/confluence-kit'
        skill = self.home / '.claude/skills/confluence'
        (self.home / '.claude').mkdir()
        # --with confluence: the package, the wrapper link and the skill link; the command confluence stays the user's.
        self.success(self.install(shell='none', modules='confluence'))
        packages = json.loads((self.profile / 'settings.json').read_text())['packages']
        self.assertEqual(1, packages.count(str(package)))
        self.assertEqual((package / 'skills/confluence/scripts/confluence-kit').resolve(), link.resolve())
        if HAS_PLUGIN:
            self.assertEqual((package / 'skills/confluence').resolve(), skill.resolve())
        else:
            # The core edition writes nothing below ~/.claude.
            self.assertEqual([], list((self.home / '.claude').iterdir()))
        self.assertFalse(os.path.lexists(self.home / '.local/bin/confluence'))

    @unittest.skipUnless(HAS_AGY, 'no packages/agy in this edition')
    def test_agy_with_memory_search_keeps_its_agy_skill_and_rule(self):
        # Defect: each install with agy removed a link to the agy skill of the memory search.
        config = self.home / '.gemini/config'
        config.mkdir(parents=True)
        package = ROOT / 'packages/memory-chain'
        links = {config / 'skills/memory-search': package / 'agy-skills/memory-search',
                 config / 'rules/memory-search.md': package / 'agy-rules/memory-search.md'}
        for mode in ('new', 'upgrade'):
            self.success(self.install(mode=mode, shell='none', modules='agy,memory-search'))
            self.assertEqual(list(links.values()), [link.resolve() for link in links])
        allow = json.loads((self.home / '.gemini/antigravity-cli/settings.json').read_text())['permissions']['allow']
        self.assertIn('command(node ' + str(package / 'agy-skills/memory-search/scripts/search.mjs') + ')', allow)
        # Without the module, the run removes the links of the kit.
        self.success(self.install(mode='upgrade', shell='none', modules='agy'))
        self.assertEqual([False, False], [os.path.lexists(link) for link in links])

    def test_memory_needs_servr_and_node_24(self):
        # The memory viewer is a section of servr, the local server: alone it is refused before the first write.
        alone = self.install(shell='none', modules='memory')
        self.assertEqual(2, alone.returncode)
        self.assertFalse(self.profile.exists())
        # A node that cannot load the dependencies (an old version, or none installed) and an npm that repairs
        # nothing: the memory step fails with its reason, after the profile step.
        self.command('node', 'exit 3\n')
        self.command('npm', 'exit 0\n')
        result = self.install(shell='none', modules='servr,memory')
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'the Walkr setup needs node')
    def test_walkr_runs_the_setup_of_the_package_for_claude_and_for_the_profile(self):
        walkr = ROOT / 'packages/walkr'
        env = {'PATH': self.env['PATH'] + ':' + str(Path(shutil.which('node')).parent), 'INSTALL_SKIP_PACKAGES': '1'}
        self.success(self.install(shell='none', modules='walkr', env=env))
        # The full edition: Walkr creates ~/.claude, and the same run links the kit skills alongside the Walkr files.
        # The core edition: the setup leaves out the Claude Code folder.
        roots = ('.claude', '.agents') if HAS_PLUGIN else ('.agents',)
        if HAS_PLUGIN:
            for name in MANIFEST['components']['walkr']['resources']['skills']:
                self.assertTrue((self.home / '.claude' / name / 'SKILL.md').is_file())
            skill = ROOT / 'packages/tenantext' / DECLARED_SKILL
            link = self.home / '.claude/skills' / skill.name
            self.assertTrue(link.is_symlink())
            self.assertEqual(skill, link.resolve())
        else:
            self.assertFalse(os.path.lexists(self.home / '.claude'))
        # The state of an install from before the retirement of the other Walkr modes: a link of the kit for a retired
        # command, and a file of another owner with a retired name. The upgrade removes only its own link.
        own = self.home / '.local/bin/walkr-core'
        own.symlink_to(walkr / 'src/walkr-core.js')
        foreign = self.home / '.local/bin/walkr-double'
        foreign.write_text('#!/bin/sh\n')
        self.success(self.install(mode='upgrade', shell='none', modules='walkr', env=env))
        self.assertFalse(own.is_symlink() or own.exists())
        self.assertEqual('#!/bin/sh\n', foreign.read_text())
        for name in MANIFEST['components']['walkr']['resources']['skills']:
            for root in roots:
                skill = (self.home / root / name / 'SKILL.md').read_text()
                self.assertNotIn('{{', skill)
        compare = (self.home / roots[0] / 'skills/walkr-compare/SKILL.md').read_text()
        self.assertIn(str(walkr / 'src/walkr-compare.js'), compare)
        feedback = (self.home / roots[0] / 'skills/walkr-feedback/SKILL.md').read_text()
        self.assertIn(str(walkr / 'src/walkr-feedback.js'), feedback)
        prompt = (self.profile / 'prompts/walkr-compare.md').read_text()
        self.assertIn(json.dumps(str(self.home / '.agents/skills/walkr-compare/SKILL.md')), prompt)
        fb_prompt = (self.profile / 'prompts/walkr-feedback.md').read_text()
        self.assertIn(json.dumps(str(self.home / '.agents/skills/walkr-feedback/SKILL.md')), fb_prompt)
        # The skills call their command by name: the link exists, points into the kit and can run.
        for name, source in (('walkr', 'cli.js'), ('walkr-compare', 'walkr-compare.js'), ('walkr-feedback', 'walkr-feedback.js')):
            link = self.home / '.local/bin' / name
            self.assertEqual((walkr / 'src' / source).resolve(), link.resolve())
            self.assertTrue(os.access(link, os.X_OK), name)
        # The package is no Pi package of the profile: its skills are templates.
        self.assertNotIn('packages/walkr', (self.profile / 'settings.json').read_text())

    @unittest.skipUnless(shutil.which('node'), 'the Walkr setup needs node')
    def test_walkr_keeps_another_file_of_a_command_name_and_reports_it(self):
        env = {'PATH': self.env['PATH'] + ':' + str(Path(shutil.which('node')).parent), 'INSTALL_SKIP_PACKAGES': '1'}
        other = self.home / '.local/bin/walkr-compare'
        other.parent.mkdir(parents=True)
        other.write_text('#!/bin/sh\n')
        result = self.install(shell='none', modules='walkr', env=env)
        self.assertEqual(1, result.returncode)
        self.assertIn('exists and is not a link', result.stderr)
        self.assertEqual('#!/bin/sh\n', other.read_text())

    @unittest.skipUnless(shutil.which('node'), 'the Walkr setup needs node')
    def test_walkr_keeps_an_unrelated_link_with_the_same_source_filename(self):
        env = {'PATH': self.env['PATH'] + ':' + str(Path(shutil.which('node')).parent), 'INSTALL_SKIP_PACKAGES': '1'}
        other = self.base / 'another-app'
        (other / 'src').mkdir(parents=True)
        (other / 'package.json').write_text(json.dumps({'name': 'another-app'}))
        source = other / 'src/cli.js'
        source.write_text('#!/usr/bin/env node\n')
        link = self.home / '.local/bin/walkr'
        link.parent.mkdir(parents=True)
        link.symlink_to(os.path.relpath(source, link.parent))
        before = os.readlink(link)
        result = self.install(shell='none', modules='walkr', env=env)
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(before, os.readlink(link))
        self.assertEqual('#!/usr/bin/env node\n', source.read_text())
        self.assertFalse((self.profile / 'prompts/walkr.md').exists())

    def test_walkr_upgrade_keeps_an_indirect_link_and_removes_a_direct_retired_link(self):
        self.command('node', 'exit 0\n')
        self.success(self.install(shell='none', modules='walkr'))
        src = self.base / 'old-walkr/src'
        src.mkdir(parents=True)
        (src.parent / 'package.json').write_text(json.dumps({'name': 'walkr'}))
        for name in ('walkr-core', 'walkr-double'):
            (src / (name + '.js')).touch()
        bin_dir = self.home / '.local/bin'
        (bin_dir / 'my-command').symlink_to(src / 'walkr-core.js')
        (bin_dir / 'walkr-core').symlink_to('my-command')
        direct = bin_dir / 'walkr-double'
        direct.symlink_to(src / 'walkr-double.js')
        self.success(self.install(mode='upgrade', shell='none', modules='walkr'))
        self.assertEqual('my-command', os.readlink(bin_dir / 'walkr-core'))
        self.assertFalse(os.path.lexists(direct))

    @unittest.skipUnless(shutil.which('node'), 'the Walkr setup needs node')
    def test_walkr_replaces_a_link_to_an_older_walkr_clone(self):
        env = {'PATH': self.env['PATH'] + ':' + str(Path(shutil.which('node')).parent), 'INSTALL_SKIP_PACKAGES': '1'}
        older = self.base / 'older clone'
        (older / 'src').mkdir(parents=True)
        shutil.copy(ROOT / 'packages/walkr/package.json', older / 'package.json')
        shutil.copy(ROOT / 'packages/walkr/src/cli.js', older / 'src/cli.js')
        link = self.home / '.local/bin/walkr'
        link.parent.mkdir(parents=True)
        link.symlink_to(os.path.relpath(older / 'src/cli.js', link.parent))
        self.success(self.install(shell='none', modules='walkr', env=env))
        self.assertEqual(ROOT / 'packages/walkr/src/cli.js', link.resolve())

    @unittest.skipUnless(shutil.which('node'), 'the Walkr setup needs node')
    def test_walkr_link_creation_failure_fails_the_module(self):
        env = {'PATH': self.env['PATH'] + ':' + str(Path(shutil.which('node')).parent), 'INSTALL_SKIP_PACKAGES': '1'}
        self.command('ln', 'exit 1\n')
        result = self.install(shell='none', modules='walkr', env=env)
        self.assertNotEqual(0, result.returncode)
        # Check only the completion marker, not the profile name or the rest of the report.
        self.assertNotRegex(result.stdout, r'(?im)^complete\b')
        self.assertFalse(os.path.lexists(self.home / '.local/bin/walkr'))
        self.assertFalse((self.profile / 'prompts/walkr.md').exists())

    def test_walkr_app_build_never_fails_the_install(self):
        # A fake node: the setup succeeds, and walkr build answers BUILD_RC. The real build never runs here.
        self.command('node', 'case "$*" in *"cli.js build --if-needed"*)\n'
                     '  echo "$*" >>"$HOME/build-calls"\n'
                     '  echo "walkr: Node 24 is required to build the app page; install Node 24" >&2; exit "$BUILD_RC";;\n'
                     'esac\nexit 0\n')
        for rc, stream in (('4', 'stdout'), ('3', 'stderr')):
            with self.subTest(rc=rc):
                result = self.install(mode='new' if rc == '4' else 'upgrade', shell='none', modules='walkr',
                                      env={'BUILD_RC': rc})
                self.success(result)
                lines = [line for line in getattr(result, stream).splitlines() if 'keeping the classic page' in line]
                self.assertEqual(1, len(lines), result.stdout + result.stderr)
                if rc != '4':
                    self.assertIn('app build failed (exit 3)', lines[0])
                self.assertTrue((self.home / '.local/bin/walkr').is_symlink())
        self.assertEqual(2, len((self.home / 'build-calls').read_text().splitlines()))
        # INSTALL_SKIP_PACKAGES skips the step.
        self.success(self.install(mode='upgrade', shell='none', modules='walkr',
                                  env={'BUILD_RC': '3', 'INSTALL_SKIP_PACKAGES': '1'}))
        self.assertEqual(2, len((self.home / 'build-calls').read_text().splitlines()))

    def test_walkr_without_node_reports_the_step_and_keeps_the_profile(self):
        result = self.install(shell='none', modules='walkr', env={'PATH': str(self.bin) + ':/usr/bin:/bin'})
        if shutil.which('node', path='/usr/bin:/bin'):
            self.skipTest('node is in the base PATH of this host')
        self.assertEqual(1, result.returncode)
        self.assertIn('the walkr step failed', result.stderr)
        self.assertTrue((self.profile / 'settings.json').is_file())

    def test_all_with_another_name_writes_nothing(self):
        result = self.install(modules='all,wiki')
        self.assertEqual(2, result.returncode)
        self.assertIn('stands alone', result.stderr)
        self.assertEqual({}, self.snapshot())

    def test_computer_use_macos_installs_its_pin_with_the_safe_settings(self):
        self.command('uname', 'echo Darwin\n')
        result = self.interactive([('Optional modules', 'computer-use-macos'), ('desktop', 'no')],
                                  '--new', 'demo', '--shell', 'none', '--yes')
        self.assertEqual(2, result.returncode)
        self.assertEqual({}, self.snapshot())
        self.success(self.install(shell='none', modules='computer-use-macos'))
        spec = 'npm:' + MANIFEST['components']['computer-use-macos']['source']['spec']
        self.assertIn(['install', spec], [json.loads(line)['args'] for line in (self.profile / 'calls.jsonl').read_text().splitlines()])
        config = self.profile / 'extensions/pi-computer-use.json'
        self.assertEqual({'browser_use': False, 'headless': True}, json.loads(config.read_text()))
        self.assertNotIn('pi-computer-use', json.loads((self.profile / 'settings.json').read_text()))
        # An upgrade repairs invalid values where the extension reads them and keeps custom values.
        config.write_text(json.dumps({'computer_use': {'browser_use': True, 'headless': 'maybe'}, 'other': 1}))
        self.success(self.install(mode='upgrade', shell='none', modules='computer-use-macos'))
        self.assertEqual({'computer_use': {'browser_use': True, 'headless': True}, 'other': 1},
                         json.loads(config.read_text()))

    def macos_upgrade_profile(self, extensions):
        self.command('uname', 'echo Darwin\n')
        self.profile.mkdir(parents=True)
        path = self.profile / 'settings.json'
        old = 'npm:@amaster.ai/pi-computer-use'
        new = 'npm:' + MANIFEST['components']['computer-use-macos']['source']['spec']
        other = {'source': old + '-extra@1.0.0', 'skills': []}
        settings = {'packages': [{'source': old + '@0.1.46', 'extensions': extensions}, other],
                    'pi-computer-use': {'toolProfile': 'full'}}
        path.write_text(json.dumps(settings))
        # Model Pi's name-based install and remove operations in the selected profile.
        self.pi.write_text(self.pi.read_text() + fr"""
import re
path = p / 'settings.json'
settings = json.loads(path.read_text())
packages = settings['packages']
def name(entry):
    source = entry if isinstance(entry, str) else entry['source']
    if not source.startswith('npm:'):
        return source
    spec = source[4:].strip({kit_inventory.JS_SPACE!r})
    match = re.fullmatch(r'(@?[^@]+(?:/[^@]+)?)(?:@([^\r\n\u2028\u2029]+))?', spec)
    return 'npm:' + (match[1] if match else spec)
action, spec = sys.argv[1:]
if action == 'install':
    for index, entry in enumerate(packages):
        if name(entry) == name(spec):
            packages[index] = spec if isinstance(entry, str) else dict(entry, source=spec)
            break
    else:
        packages.append(spec)
if action == 'remove':
    settings['packages'] = [entry for entry in packages if name(entry) != name(spec)]
path.write_text(json.dumps(settings))
""")
        return path, old, new

    def test_computer_use_macos_replaces_only_the_old_package_after_consent(self):
        path, old, new = self.macos_upgrade_profile(['dist/index.js'])
        # An inclusion needs a verified profile copy, not a possible global install.
        root = self.profile / 'npm/node_modules' / old[4:]
        (root / 'dist').mkdir(parents=True)
        (root / 'dist/index.js').touch()
        manifest = self.base / 'outside.json'
        manifest.write_text(json.dumps({'name': old[4:], 'version': '0.1.46',
                                        'pi': {'extensions': ['./dist/index.js']}}))
        (root / 'package.json').symlink_to(manifest)
        before = self.snapshot()
        self.assertEqual(2, self.install(mode='upgrade', shell='none', modules='computer-use-macos').returncode)
        self.assertEqual(before, self.snapshot())
        manifest.replace(root / 'package.json')
        original = path.read_text()
        settings = json.loads(original)
        before = self.snapshot()
        result = self.interactive([('Optional modules', 'computer-use-macos'), ('desktop', 'no')],
                                  '--upgrade', 'demo', '--shell', 'none', '--yes')
        self.assertEqual(2, result.returncode)
        self.assertEqual(before, self.snapshot())
        self.success(self.install(mode='upgrade', shell='none', modules='computer-use-macos'))
        current = json.loads(path.read_text())
        self.assertIn(settings['packages'][1], current['packages'])
        self.assertIn(new, current['packages'])
        self.assertNotIn(settings['packages'][0], current['packages'])
        self.assertEqual(settings['pi-computer-use'], current['pi-computer-use'])
        self.assertIn(original, [file.read_text() for file in self.profile.glob('settings.json.backup-*')])
        self.success(self.install(mode='upgrade', shell='none', modules='computer-use-macos'))
        calls = [json.loads(line)['args'] for line in (self.profile / 'calls.jsonl').read_text().splitlines()]
        self.assertEqual([['remove', old]], [args for args in calls if args[0] == 'remove'])
        self.assertLess(calls.index(['install', new]), calls.index(['remove', old]))

    def test_computer_use_macos_keeps_exclusions_disabled(self):
        path, _, new = self.macos_upgrade_profile([])
        settings = json.loads(path.read_text())
        for pattern in ('!dist/index.js', '!dist/*.@(js|ts)'):
            with self.subTest(pattern=pattern):
                settings['packages'][0]['extensions'] = [pattern]
                path.write_text(json.dumps(settings))
                self.success(self.install(mode='upgrade', shell='none', modules='computer-use-macos'))
                packages = json.loads(path.read_text())['packages']
                self.assertIn({'source': new, 'extensions': []}, packages)
                self.assertNotIn(new, packages)

    def test_computer_use_macos_keeps_a_disabled_npm_alias_off(self):
        path, old, new = self.macos_upgrade_profile([])
        settings = json.loads(path.read_text())
        old_pin = settings['packages'][0]['source']
        global_file = self.base / 'global' / new[4:].rsplit('@', 1)[0] / 'extensions/computer-use.ts'
        for source, extensions in ((old + '@' + new, []),
                                   (new.rsplit('@', 1)[0] + '@' + old_pin, []),
                                   (new, ['-' + str(global_file)])):
            with self.subTest(source=source):
                settings['packages'][0] = {'source': source, 'extensions': extensions}
                path.write_text(json.dumps(settings))
                before = self.snapshot()
                result = self.install(mode='upgrade', shell='none', modules='computer-use-macos')
                self.assertEqual(2, result.returncode)
                self.assertEqual(before, self.snapshot())

        legacy = {'source': old + '@' + old_pin, 'extensions': []}
        settings['packages'][0] = legacy
        path.write_text(json.dumps(settings))
        self.success(self.install(mode='upgrade', shell='none', modules='computer-use-macos'))
        packages = json.loads(path.read_text())['packages']
        self.assertNotIn(legacy, packages)
        self.assertIn({'source': new, 'extensions': []}, packages)
        self.assertNotIn(new, packages)

    def test_computer_use_macos_ignores_finder_metadata_and_stays_off(self):
        path, _, new = self.macos_upgrade_profile([])
        entry = {'source': new, 'extensions': ['!extensions/computer-use.ts']}
        path.write_text(json.dumps({'packages': [entry]}))
        name, version = new[4:].rsplit('@', 1)
        root = self.profile / 'npm/node_modules' / name
        (root / 'extensions').mkdir(parents=True)
        (root / 'extensions/computer-use.ts').touch()
        (root / 'extensions/.DS_Store').touch()
        (root / 'package.json').write_text(json.dumps({'name': name, 'version': version,
                                                       'pi': {'extensions': ['./extensions']}}))
        cid = 'computer-use-macos'
        self.success(self.install(mode='upgrade', shell='none', modules=cid))
        inv = kit_inventory.Inventory(ROOT, self.profile, self.home, 'demo', self.env)
        inv.resolve()
        self.assertIn(entry, inv.registered)
        self.assertIs(kit_inventory.npm_state(inv, cid, inv.components[cid])['active'], False)

    def test_computer_use_macos_failed_install_keeps_the_old_package(self):
        path, _, new = self.macos_upgrade_profile(['!dist/index.js'])
        legacy = json.loads(path.read_text())['packages'][0]
        result = self.install(mode='upgrade', shell='none', modules='computer-use-macos', env={'FAKE_FAIL': '1'})
        self.assertEqual(1, result.returncode)
        self.assertIn(legacy, json.loads(path.read_text())['packages'])
        calls = [json.loads(line)['args'] for line in (self.profile / 'calls.jsonl').read_text().splitlines()]
        self.assertIn(['install', new], calls)
        self.assertFalse(any(args[0] == 'remove' for args in calls))

    def test_computer_use_macos_refuses_unsafe_destinations(self):
        self.command('uname', 'echo Darwin\n')
        self.profile.mkdir(parents=True)
        before = self.snapshot()
        result = self.install(mode='upgrade', shell='none', modules='computer-use-macos',
                              env={'PI_COMPUTER_USE_HELPER_APP_PATH': str(self.home)})
        self.assertEqual(2, result.returncode)
        self.assertEqual(before, self.snapshot())
        (self.profile / 'extensions').symlink_to(self.home)
        before = self.snapshot()
        self.assertEqual(2, self.install(mode='upgrade', shell='none', modules='computer-use-macos').returncode)
        self.assertEqual(before, self.snapshot())

    def test_computer_use_and_its_plugin_need_their_own_yes(self):
        self.command('uname', 'echo Linux\n')
        self.command('claude', 'echo "$*" >> "$HOME/claude-calls"\necho "[]"\n')
        (self.home / '.claude').mkdir()
        before = self.snapshot()
        result = self.interactive([('Optional modules', 'computer-use'), ('desktop', 'no')],
                                  '--new', 'demo', '--shell', 'none', '--yes')
        self.assertEqual(2, result.returncode)
        self.assertEqual(before, self.snapshot())
        # --yes approves the profile only. Without a terminal or --claude-plugin, no plugin step runs.
        self.success(self.install(shell='none', modules='computer-use'))
        spec = 'npm:' + MANIFEST['components']['computer-use']['source']['spec']
        self.assertIn(spec, (self.profile / 'calls.jsonl').read_text())
        calls = self.home / 'claude-calls'
        if not HAS_PLUGIN:
            # The core edition asks no plugin question and calls no claude.
            self.success(self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'computer-use', '--yes'))
            self.assertFalse(calls.exists())
            self.assertEqual([], os.listdir(self.home / '.claude'))
            return
        result = self.interactive([('Claude Code plugin', 'no')],
                                  '--upgrade', 'demo', '--shell', 'none', '--with', 'computer-use', '--yes')
        self.success(result)
        # The tenantext plugin row runs with ~/.claude (full edition); the computer-use plugin needs its yes.
        self.assertNotIn('computer-use-linux', calls.read_text() if calls.exists() else '')
        self.success(self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'computer-use',
                                      '--yes', '--claude-plugin'))
        self.assertIn('computer-use-linux', (self.home / 'claude-calls').read_text())

    @unittest.skipUnless(HAS_PLUGIN, 'no Claude Code part in this edition')
    def test_claude_telemetry_keeps_existing_settings_and_env_values(self):
        self.command('claude', 'echo "[]"\n')
        path = self.home / '.claude/settings.json'
        path.parent.mkdir()
        settings = {'env': {'DISABLE_TELEMETRY': 'true', 'EDITOR': 'vi'},
                    'permissions': {'allow': ['Read']}, 'enabledPlugins': {'local': False}}
        path.write_text(json.dumps(settings))
        path.chmod(0o640)
        self.success(self.install())
        settings['env']['DISABLE_ERROR_REPORTING'] = '1'
        self.assertEqual(settings, json.loads(path.read_text()))
        self.assertEqual(0o640, stat.S_IMODE(path.stat().st_mode))

    def test_no_claude_settings_without_claude_setup(self):
        path = self.home / '.claude/settings.json'
        self.command('claude', 'echo "[]"\n')
        self.success(self.install())
        self.assertFalse(path.exists())
        (self.bin / 'claude').rename(self.bin / 'unused')
        path.parent.mkdir(exist_ok=True)
        self.success(self.install(mode='upgrade'))
        self.assertFalse(path.exists())

    @unittest.skipUnless(HAS_PLUGIN, 'no Claude Code plugin in this edition')
    def test_tenantext_plugin_is_installed_or_updated_for_the_user(self):
        (self.home / '.claude').mkdir()
        # No claude command: the row is skipped.
        self.success(self.install(shell='none'))
        self.command('claude', 'echo "$*" >> "$HOME/claude-calls"\n'
                               'case "$*" in\n'
                               '  "plugin marketplace list --json") cat "$HOME/markets.json" 2>/dev/null || echo "[]" ;;\n'
                               '  "plugin list --json") cat "$HOME/plugins.json" 2>/dev/null || echo "[]" ;;\n'
                               'esac\n')
        calls = self.home / 'claude-calls'
        # A new host: the marketplace from the kit clone, then the plugin for the user.
        self.success(self.install(mode='upgrade', shell='none'))
        self.assertEqual(['plugin marketplace add ' + str(ROOT / 'packages/tenantext'),
                          'plugin install tenantext@tenantext --scope user'],
                         [line for line in calls.read_text().splitlines() if '--json' not in line])
        # An installed plugin: both get an update, and no second install runs.
        (self.home / 'markets.json').write_text(json.dumps([{'name': 'tenantext'}]))
        (self.home / 'plugins.json').write_text(json.dumps([{'id': 'tenantext@tenantext', 'scope': 'user'}]))
        calls.write_text('')
        self.success(self.install(mode='upgrade', shell='none'))
        self.assertEqual(['plugin marketplace update tenantext', 'plugin update tenantext@tenantext --scope user'],
                         [line for line in calls.read_text().splitlines() if '--json' not in line])

    @unittest.skipUnless(HAS_PLUGIN, 'no Claude Code part in this edition')
    def test_claude_plugin_steps_unset_slot_claude_config_dir(self):
        self.command('uname', 'echo Linux\n')
        (self.home / '.claude').mkdir()
        slot_dir = self.home / '.local/state/claude-accounts/2'
        slot_dir.mkdir(parents=True)
        self.command('claude', 'printf "%s|%s\\n" "${CLAUDE_CONFIG_DIR-unset}" "$*" >> "$HOME/claude-env-calls"\n'
                               'echo "[]"\n')
        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'computer-use',
                                      '--yes', '--claude-plugin', env={'CLAUDE_CONFIG_DIR': str(slot_dir)}))
        lines = (self.home / 'claude-env-calls').read_text().splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertTrue(line.startswith('unset|'), line)

    def test_dummies_runs_the_skill_script_for_the_profile_only_on_its_yes(self):
        # A fake state.py records its call; the real one would write the state file of the tester.
        kit = self.kit_copy(self.base / 'kit')
        scripts = kit / 'packages/tenantext/skills/coordinator-skills/dummies/scripts'
        scripts.mkdir(parents=True)
        (scripts / 'state.py').write_text('''import json, os, sys
with open(os.path.join(os.environ['HOME'], 'state-calls'), 'a') as f:
    f.write(json.dumps({'args': sys.argv[1:], 'profile': os.environ.get('PI_CODING_AGENT_DIR')}) + '\\n')
print('dummies: on for pi | autostart: AGENTS.md')
''')
        calls = self.home / 'state-calls'
        self.success(self.install(shell='none', script=kit / 'install.sh'))
        self.assertFalse(calls.exists())
        self.success(self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'none', '--yes', '--dummies',
                                      script=kit / 'install.sh'))
        recorded = [json.loads(line) for line in calls.read_text().splitlines()]
        self.assertEqual(['on', '--harness', 'pi', '--autostart'], recorded[0]['args'])
        self.assertEqual({str(self.profile)}, {call['profile'] for call in recorded})

    def test_herdr_pi_integration_goes_into_the_profile_only(self):
        # The live agent directory of the environment must not get the reporter.
        self.success(self.install(shell='none'))
        self.command('herdr', 'echo "$PI_CODING_AGENT_DIR $*" >> "$HOME/herdr-calls"\n')
        self.success(self.install(mode='upgrade', shell='none'))
        self.assertEqual(str(self.profile) + ' integration install pi\n', (self.home / 'herdr-calls').read_text())

    def test_the_profile_gets_the_herdr_commands_under_both_names(self):
        # Pi names a prompt after its file and loads one prompt for each real file, so the two names need two files.
        self.success(self.install(shell='none'))
        for command in ('handoff_coordinator', 'spawn_agent', 'free-review'):
            text = (ROOT / 'packages/tenantext/skills/herdr/commands' / (command + '.md')).read_text()
            links = [self.profile / 'prompts' / (name + '.md') for name in (command, 'tenantext:' + command)]
            for link in links:
                self.assertTrue(link.is_symlink(), link.name)
                self.assertEqual(text, link.read_text(), link.name)
            self.assertNotEqual(links[0].resolve(), links[1].resolve(), command)

    def test_dry_run_and_inventory_write_nothing(self):
        # A moved package entry: the plan proposes a settings change, and the dry run still writes nothing.
        self.command('uname', 'echo Linux\n')
        self.command('claude', 'echo "$*" >> "$HOME/claude-calls"\n')
        (self.home / '.claude').mkdir()
        self.profile.mkdir(parents=True)
        (self.profile / 'settings.json').write_text(json.dumps({'packages': ['/old/kit/packages/tenantext']}))

        def state():
            # The mode, the link target or the bytes of each path of the home directory.
            return {str(p.relative_to(self.home)): (stat.S_IMODE(p.lstat().st_mode), os.readlink(p) if p.is_symlink()
                                                    else p.read_bytes() if p.is_file() else None)
                    for p in self.home.rglob('*')}
        before = state()
        result = self.run_install('--upgrade', 'demo', '--shell', 'bash', '--with', 'wiki', '--dummies', '--dry-run')
        self.success(result)
        self.assertIn('npm:' + MANIFEST['components']['wiki']['source']['spec'], result.stdout)
        self.assertEqual(before, state())
        # The plugin question comes before the dry-run exit, so its yes is in the plan. The core edition asks none
        # and plans no plugin.
        if HAS_PLUGIN:
            result = self.interactive([('Claude Code plugin', 'yes')],
                                      '--upgrade', 'demo', '--shell', 'none', '--with', 'computer-use', '--dry-run')
        else:
            result = self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'computer-use', '--dry-run')
        self.success(result)
        self.assertEqual(HAS_PLUGIN, any('claude-code-plugin' in line and 'install' in line
                                         for line in result.stdout.splitlines()), result.stdout)
        self.assertEqual(before, state())
        self.success(self.run_install('--upgrade', 'demo', '--inventory'))
        # --inventory passes --runtime on and refuses a runtime that a run refuses.
        result = self.run_install('--upgrade', 'demo', '--inventory', '--runtime', str(self.home / 'missing-runtime'))
        self.assertEqual(2, result.returncode, result.stdout)
        self.assertEqual(before, state())

    def fake_pi_runtime(self, root):
        pi_pkg = root / 'lib/node_modules/@earendil-works/pi-coding-agent'
        cli = pi_pkg / 'dist/bundle/cli.js'
        cli.parent.mkdir(parents=True)
        cli.write_text('#!/bin/sh\nexit 0\n')
        cli.chmod(0o700)
        sources = {'pi-coding-agent': pi_pkg}
        for name in ('pi-ai', 'pi-tui'):
            folder = pi_pkg / 'node_modules/@earendil-works' / name
            folder.mkdir(parents=True)
            sources[name] = folder
        binary = root / 'bin/pi'
        binary.parent.mkdir(parents=True)
        binary.symlink_to('../lib/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js')
        return binary, sources

    def test_install_creates_missing_tenantext_pi_links_and_keeps_correct_link(self):
        kit = self.kit_copy(self.base / 'kit')
        (kit / 'packages/tenantext').mkdir(parents=True, exist_ok=True)
        binary, sources = self.fake_pi_runtime(self.base / 'pi-runtime')
        scope = kit / 'packages/tenantext/node_modules/@earendil-works'

        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      '--runtime', str(binary), script=kit / 'install.sh'))
        for name, target in sources.items():
            link = scope / name
            self.assertTrue(link.is_symlink(), name)
            self.assertEqual(target.resolve(), link.resolve())

        # Replace one link with an equivalent relative symlink and drop another to verify upgrade keeps the correct
        # link untouched while creating the missing one.
        kept = scope / 'pi-ai'
        kept.unlink()
        relative = os.path.relpath(sources['pi-ai'], scope)
        kept.symlink_to(relative, target_is_directory=True)
        (scope / 'pi-tui').unlink()

        self.success(self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      '--runtime', str(binary), script=kit / 'install.sh'))
        self.assertEqual(relative, os.readlink(kept))
        self.assertTrue((scope / 'pi-tui').is_symlink())
        self.assertEqual(sources['pi-tui'].resolve(), (scope / 'pi-tui').resolve())
        self.assertEqual(sources['pi-coding-agent'].resolve(), (scope / 'pi-coding-agent').resolve())

    def test_upgrade_to_a_new_pi_runtime_moves_the_tenantext_pi_links(self):
        # A Pi runtime upgrade goes to a new folder; links that stay on the old runtime load the old Pi packages.
        kit = self.kit_copy(self.base / 'kit')
        (kit / 'packages/tenantext').mkdir(parents=True, exist_ok=True)
        old, _ = self.fake_pi_runtime(self.base / 'pi-runtime-a')
        new, sources = self.fake_pi_runtime(self.base / 'pi-runtime-b')
        scope = kit / 'packages/tenantext/node_modules/@earendil-works'

        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      '--runtime', str(old), script=kit / 'install.sh'))
        self.success(self.run_install('--upgrade', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      '--runtime', str(new), script=kit / 'install.sh'))
        for name, target in sources.items():
            self.assertEqual(target.resolve(), (scope / name).resolve(), name)

    def test_install_keeps_real_folder_and_file_at_tenantext_pi_link_path(self):
        kit = self.kit_copy(self.base / 'kit')
        (kit / 'packages/tenantext').mkdir(parents=True, exist_ok=True)
        binary, sources = self.fake_pi_runtime(self.base / 'pi-runtime')
        scope = kit / 'packages/tenantext/node_modules/@earendil-works'
        scope.mkdir(parents=True)
        folder = scope / 'pi-ai'
        folder.mkdir()
        marker = folder / 'installed.txt'
        marker.write_text('keep package')
        regular = scope / 'pi-tui'
        regular.write_text('keep file')

        self.success(self.run_install('--new', 'demo', '--shell', 'none', '--with', 'none', '--yes',
                                      '--runtime', str(binary), script=kit / 'install.sh'))
        self.assertFalse(folder.is_symlink())
        self.assertTrue(folder.is_dir())
        self.assertEqual('keep package', marker.read_text())
        self.assertFalse(regular.is_symlink())
        self.assertTrue(regular.is_file())
        self.assertEqual('keep file', regular.read_text())
        self.assertTrue((scope / 'pi-coding-agent').is_symlink())
        self.assertEqual(sources['pi-coding-agent'].resolve(), (scope / 'pi-coding-agent').resolve())

    def test_tenantext_pi_link_apply_keeps_a_folder_swapped_in_after_plan(self):
        # The install path must never delete a real directory if a planned link is swapped before apply.
        package = self.base / 'kit/packages/tenantext'
        package.mkdir(parents=True)
        old, _ = self.fake_pi_runtime(self.base / 'pi-runtime-a')
        new, sources = self.fake_pi_runtime(self.base / 'pi-runtime-b')
        pi_links.apply_plan(pi_links.plan_links(pi_links.runtime_modules(old), package))
        entries = pi_links.plan_links(pi_links.runtime_modules(new), package)
        swapped = package / 'node_modules/@earendil-works/pi-coding-agent'
        self.assertTrue(any(entry['destination'] == swapped and entry['action'] == 'replace' for entry in entries))
        swapped.unlink()
        swapped.mkdir()
        marker = swapped / 'keep.txt'
        marker.write_text('keep data')

        pi_links.apply_plan(entries)
        self.assertFalse(swapped.is_symlink())
        self.assertTrue(swapped.is_dir())
        self.assertEqual('keep data', marker.read_text())
        self.assertEqual(sources['pi-ai'].resolve(),
                         (package / 'node_modules/@earendil-works/pi-ai').resolve())

    def test_symlink_profiles_cannot_target_live_or_clone(self):
        self.profile.parent.mkdir(parents=True)
        live = self.home / '.pi/agent'
        live.mkdir()
        self.profile.symlink_to(live, target_is_directory=True)
        before = self.snapshot()
        self.assertEqual(2, self.install(mode='upgrade').returncode)
        self.assertEqual(before, self.snapshot())


if __name__ == '__main__':
    unittest.main()

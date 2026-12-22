"""The /configuratr page of servr: no key of the never-list, no value under it and no text of the inventory child
reaches the data, the HTML of the page or the JSON reads of the app page, and the page and the reads need the login on
the public origin."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

from tests.test_servr import request, signed
from tests.test_servr_login import cookie_of, log_in
from tests.test_servr_walkr import PublicOrigin, server_modules

server_modules()
import edition  # noqa: E402

# The harnesses of the edition of this tree: a write test of another harness does not run in it.
EDITION = edition.harnesses()
# Plain markers: each value sits under a key of the never-list, so no answer and no data may hold one of them.
HIDDEN = {'env': 'mark-env-0a1', 'token': 'mark-token-0a2', 'headers': 'mark-headers-0a3',
          'permissions': 'mark-permissions-0a4', 'nested': 'mark-nested-0a5', 'deep': 'mark-deep-0a6'}
# Key names of the test files that hold a word of the never-list.
HIDDEN_NAMES = ('markerToken', 'nestedSecretName', 'deepApiKey')
SHOWN = 'mark-model-0b1'
# Plain markers of the inventory: the last stderr line of a failed run, and values inside a version object.
CHILD = {'stderr': 'mark-stderr-0c1', 'blocked': 'mark-version-0c2', 'other': 'mark-version-0c3'}


def settings_text():
    data = {'model': SHOWN, 'defaultModel': SHOWN, 'env': {'MARK_ENV': HIDDEN['env']},
            'markerToken': HIDDEN['token'], 'headers': {'X-Mark': HIDDEN['headers']},
            'permissions': {'allow': [HIDDEN['permissions']]},
            'packages': [{'source': 'npm:mark-package', 'nestedSecretName': HIDDEN['nested'],
                          'options': {'deepApiKey': HIDDEN['deep']}}],
            'enabledPlugins': {'mark-plugin': True, 'env': HIDDEN['env'], 'nested': {'headers': HIDDEN['headers']}}}
    return json.dumps(data)


def seed_settings(home):
    """The same settings file with secret-shaped keys for Pi, Claude Code and agy, in a scratch home."""
    for place in ('.pi/profiles/tenant-pi', '.claude', '.gemini/antigravity-cli'):
        path = Path(home) / place / 'settings.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(settings_text())


def leaks(text):
    return [value for value in (*HIDDEN.values(), *HIDDEN_NAMES, *CHILD.values()) if value in text]


# The fields of the inventory read that only the local address gets: the facts of the edit controls.
EDIT_FIELDS = ('choices', 'skillsVersion', 'skillsOff', 'snapshotButton')


def answers(page, data):
    """The JSON texts of the app page for `data`: the inventory without and with the edit facts, and each
    explanation."""
    return ([json.dumps(page.inventory(data, edit)) for edit in (False, True)]
            + [json.dumps(page.explanation(item)) for item in data['explanations']])


def inventory_kit(folder, script):
    """A scratch kit with one catalog item and the inventory script `script` (Python source)."""
    kit = Path(folder)
    (kit / 'scripts').mkdir(parents=True)
    (kit / 'scripts' / 'kit_inventory.py').write_text(script)
    (kit / 'config').mkdir()
    (kit / 'config' / 'catalog.json').write_text(json.dumps(
        {'groups': [{'id': 'mark-group', 'title': 'Mark'}], 'items': [{'name': 'mark-item', 'group': 'mark-group'}]}))
    return kit


class ConfiguratrTests(unittest.TestCase):
    def test_with_no_profile_key_the_page_reads_the_profile_of_the_pi_launcher(self):
        server_modules()
        import configuratr_page
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        tenant_pi = home / '.pi/profiles/tenant-pi'
        # No launcher: the default profile stays, so a computer with the profile tenant-pi keeps its page.
        self.assertEqual(tenant_pi, configuratr_page.places({}, home)['profile'])
        bin_dir, main = home / '.local/bin', home / '.pi/profiles/main'
        bin_dir.mkdir(parents=True)
        (bin_dir / 'main').write_text(f'#!/bin/sh\n# tenant-pi launcher: main\n# tenant-pi runtime: pi\n'
                                      f'export PI_CODING_AGENT_DIR={main}\nexec /bin/true "$@"\n', encoding='utf-8')
        (bin_dir / 'pi').symlink_to('main')
        self.assertEqual(main, configuratr_page.places({}, home)['profile'])
        # The profile key of the servr config wins.
        other = str(home / 'other')
        self.assertEqual(Path(other), configuratr_page.places({'configuratr': {'profile': other}}, home)['profile'])

    def test_a_save_after_the_launcher_moves_to_another_profile_writes_nothing(self):
        # Defect: each request resolves the profile again and the version covers only the bytes, so a confirmed save
        # changes the settings of another profile with the same bytes.
        server_modules()
        import configuratr_write
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        bin_dir = home / '.local/bin'
        bin_dir.mkdir(parents=True)
        before = {}
        for name in ('main', 'other'):
            profile = home / '.pi/profiles' / name
            before[name] = write_json(profile / 'settings.json', {'defaultModel': SHOWN, 'theme': 'dark'})
            (bin_dir / name).write_text(f'#!/bin/sh\n# tenant-pi launcher: {name}\n# tenant-pi runtime: pi\n'
                                        f'export PI_CODING_AGENT_DIR={profile}\nexec /bin/true "$@"\n',
                                        encoding='utf-8')
        (bin_dir / 'pi').symlink_to('main')
        body = {'file': 'pi', 'key': 'theme', 'value': 'light'}
        files, _ = configuratr_write.paths({}, home)
        version = configuratr_write.preview(files, home, body)['version']
        (bin_dir / 'pi').unlink()
        (bin_dir / 'pi').symlink_to('other')
        files, _ = configuratr_write.paths({}, home)
        self.assertEqual(home / '.pi/profiles/other/settings.json', files['pi'])
        with self.assertRaises(configuratr_write.Refusal) as refused:
            configuratr_write.save(files, home, {**body, 'version': version})
        self.assertEqual(409, refused.exception.status)
        for name, raw in before.items():
            path = home / '.pi/profiles' / name / 'settings.json'
            self.assertEqual(raw, path.read_bytes(), name)
            self.assertEqual([], backups(path), name)
        # A passing control: the version of the profile that the launcher selects now saves.
        version = configuratr_write.preview(files, home, body)['version']
        self.assertTrue(configuratr_write.save(files, home, {**body, 'version': version})['changed'])
        self.assertEqual(before['main'], (home / '.pi/profiles/main/settings.json').read_bytes())

    def test_the_data_and_the_html_hold_no_key_of_the_never_list(self):
        server_modules()
        import configuratr_page
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        seed_settings(temp.name)
        inventory = configuratr_page.Inventory(run=lambda kit, profile: {'items': {}, 'error': None})
        data = configuratr_page.gather({}, inventory, home=temp.name)
        self.assertEqual([], leaks(json.dumps(data)))
        self.assertEqual([], leaks(configuratr_page.render(data)))
        for text in answers(configuratr_page, data):
            self.assertEqual([], leaks(text))
        # The inventory read sends the keys of the page: the allowed ones, never a key of the never-list.
        for block in configuratr_page.inventory(data, True)['settings']:
            self.assertFalse({'env', 'headers', 'permissions'} & {row['key'] for row in block['keys']})
            self.assertIn(SHOWN, json.dumps(block['keys']), block['harness'])
        for block in data['settings']:
            self.assertEqual('ok', block['state'], block['harness'])
            self.assertFalse({'env', 'headers', 'permissions'} & {row['key'] for row in block['keys']})
        # The allowed keys still show, so the check above is not empty.
        self.assertIn(SHOWN, json.dumps(data))
        # The inventory child: a failed run with a line on stderr, and a version that is an object with a key of the
        # never-list. The page shows the exit status and no version.
        failed = f'import sys\nsys.stderr.write({CHILD["stderr"]!r} + "\\n")\nsys.exit(3)\n'
        item = {'name': 'mark-item', 'installed': True, 'active': True,
                'version_installed': {'apiKey': CHILD['blocked']}, 'version_pinned': {'note': CHILD['other']}}
        done = f'import json\nprint(json.dumps({{"items": [{item!r}]}}))\n'
        for name, script in (('failed', failed), ('object', done)):
            kit = inventory_kit(Path(temp.name) / name, script)
            data = configuratr_page.gather({'configuratr': {'kit': str(kit)}}, configuratr_page.Inventory(),
                                           home=temp.name)
            self.assertEqual([], leaks(json.dumps(data)), name)
            self.assertEqual([], leaks(configuratr_page.render(data)), name)
            for text in answers(configuratr_page, data):
                self.assertEqual([], leaks(text), name)
            state, error = data['groups'][0]['items'][0]['state'], data['inventoryError']
            if name == 'failed':
                # The words of the error may change; it is a text that names the exit status.
                self.assertEqual('unknown', state)
                self.assertIsInstance(error, str)
                self.assertRegex(error, r'\b3\b')
            else:
                self.assertEqual(('on', None), (state, error), name)


class ConfiguratrPageTests(PublicOrigin, unittest.TestCase):
    def test_the_page_needs_the_login_and_shows_no_key_of_the_never_list(self):
        seed_settings(self.scratch.home)
        self.start()
        status, headers, body = self.public('/configuratr')
        self.assertEqual((303, '/login'), (status, headers.get('location', '').split('?')[0]))
        self.assertNotIn(SHOWN, body.decode())
        # The CLI token is not valid on the public origin.
        status, _, body = self.public('/configuratr', headers=signed(self.scratch.port, {}))
        self.assertEqual(401, status)
        self.assertNotIn(SHOWN, body.decode())
        status, _, body = request(self.scratch.port, '/configuratr')
        self.assertEqual(200, status)
        self.assertEqual([], leaks(body.decode()))
        self.assertIn(SHOWN, body.decode())

    def test_the_json_reads_need_the_login_and_the_public_one_has_no_edit_facts(self):
        # Defect: a JSON read of the app page shows a key of the never-list, answers with no sign-in, or gives the
        # public address the facts of the edit controls (the lock notes, the version token of the skills table).
        seed_settings(self.scratch.home)
        self.start()
        inventory, explanation = '/api/v1/configuratr/inventory', '/api/v1/configuratr/explanations/x-other-skills'
        for path in (inventory, explanation):
            status, _, body = self.public(path)
            self.assertEqual(401, status, path)
            self.assertNotIn(SHOWN, body.decode())
        cookie = self.session()
        status, _, body = request(self.scratch.port, inventory)
        self.assertEqual(200, status)
        local = json.loads(body)
        status, _, body = self.public(inventory, cookie=cookie)
        self.assertEqual(200, status)
        public = json.loads(body)
        for answer in (local, public):
            self.assertEqual([], leaks(json.dumps(answer)))
            self.assertIn(SHOWN, json.dumps(answer['settings']))
        self.assertEqual((True, False), (local['edit'], public['edit']))
        self.assertIn('skillsVersion', local)
        self.assertTrue(any('locks' in skill for skill in local['skills']))
        self.assertEqual([], [field for field in EDIT_FIELDS if field in public])
        self.assertEqual([], [skill['path'] for skill in public['skills'] if {'locks', 'hints'} & set(skill)])
        self.assertEqual([], [block['harness'] for block in public['settings'] if 'controls' in block])
        self.assertNotIn('current', public['modelsFile'])
        for answer in (request(self.scratch.port, explanation), self.public(explanation, cookie=cookie)):
            self.assertEqual(200, answer[0])
            self.assertEqual('x-other-skills', json.loads(answer[2])['id'])


def write_json(path, data):
    """The file as the harnesses write it: an indent of 2 and a final newline. Returns its bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + '\n')
    return path.read_bytes()


def backups(path):
    return sorted(path.parent.glob(path.name + '.bak-*'))


class LocalWrites(PublicOrigin):
    """The login session and the write requests of the local address. Mix it in before unittest.TestCase."""

    def local_cookie(self):
        key = (self.scratch.home / '.config/tenant-servr/admin-key').read_text().strip()
        status, headers = log_in(self.scratch.port, key)
        self.assertEqual(303, status)
        return cookie_of(headers)

    def write(self, action, body, cookie=None, origin=True, token=False):
        headers = {'Content-Type': 'application/json'}
        if origin:
            headers['Origin'] = self.origin_local if origin is True else origin
        if cookie:
            headers['Cookie'] = cookie
        status, _, answer = request(self.scratch.port, f'/api/configuratr/{action}', method='POST', headers=headers,
                                    body=json.dumps(body).encode(), token=token)
        return status, answer


class ConfiguratrWriteTests(LocalWrites, unittest.TestCase):
    """The writes of the edit form: the local address only, a live session, the own Origin, the editable keys only,
    a backup copy first and one changed entry."""

    def setUp(self):
        super().setUp()
        home = self.scratch.home
        self.claude = home / '.claude' / 'settings.json'
        self.pi = home / '.pi' / 'profiles' / 'tenant-pi' / 'settings.json'
        self.herdr = home / '.config' / 'herdr-skill' / 'models.json'
        self.before = {
            self.claude: write_json(self.claude, {
                'env': {'MARK_ENV': HIDDEN['env']}, 'permissions': {'allow': [HIDDEN['permissions']]},
                'model': SHOWN, 'theme': 'dark', 'enabledPlugins': {'mark-plugin': True}}),
            self.pi: write_json(self.pi, {'defaultModel': SHOWN, 'packages': ['npm:mark-package'],
                                          'modelThinkingLevels': {'mark-a': 'low'}}),
            self.herdr: write_json(self.herdr, {'roles': {
                'worker': {'claude': {'model': 'mark-worker', 'thinking': 'high'}, 'pi': {'model': 'mark-pi'}},
                'reviewer': {'slots': {'1': {'harness': 'pi', 'model': 'mark-slot'}}}}}),
        }
        self.start()
        self.origin_local = f'http://127.0.0.1:{self.scratch.port}'

    def assert_unchanged(self):
        for path, raw in self.before.items():
            self.assertEqual(raw, path.read_bytes(), path.name)
            self.assertEqual([], backups(path), path.name)

    def test_a_write_through_the_public_address_is_refused_and_the_page_has_no_edit_control(self):
        # Defect: the write routes or the edit controls reach the public address.
        cookie = self.session()
        body = json.dumps({'file': 'claude', 'key': 'theme', 'value': 'light'}).encode()
        for action in ('preview', 'save', 'skills/preview', 'skills/save'):
            status, _, _ = self.public(f'/api/configuratr/{action}', 'POST', cookie=cookie, body=body, headers={
                'Origin': self.origin, 'Content-Type': 'application/json'})
            self.assertEqual(404, status, action)
        # The edit controls are each form and the review dialog: the public page holds neither.
        status, _, page = self.public('/configuratr', cookie=cookie)
        self.assertEqual(200, status)
        self.assertNotIn(b'<form', page)
        self.assertNotIn(b'<dialog', page)
        status, _, page = request(self.scratch.port, '/configuratr', headers={'Cookie': self.local_cookie()},
                                  token=False)
        self.assertEqual(200, status)
        self.assertIn(b'<form', page)
        self.assertIn(b'<dialog', page)
        self.assert_unchanged()

    def test_a_key_outside_the_editable_set_is_refused(self):
        # Defect: a key that loads code (packages, enabledPlugins) or a key of the never-list becomes writable.
        cookie = self.local_cookie()
        for file, key, value in (('pi', 'packages', ['npm:mark-other']), ('pi', 'extensions', []),
                                 ('pi', 'skills', []), ('claude', 'enabledPlugins', {'mark-plugin': False}),
                                 ('claude', 'env', {}), ('claude', 'permissions', {}), ('claude', 'mark-key', 1),
                                 ('mark-file', 'model', 'x'), ('herdr', 'mark-key', None)):
            for action in ('preview', 'save'):
                body = {'file': file, 'key': key, 'value': value, 'version': '0' * 64}
                self.assertEqual(400, self.write(action, body, cookie)[0], (action, file, key))
        self.assert_unchanged()

    def test_a_herdr_agy_entry_with_a_thinking_level_that_spawn_refuses_is_refused(self):
        # Defect: a saved agy cell or slot that spawn.py refuses at each later launch of the role (off, minimal, or a
        # model slug that carries another effort).
        cookie = self.local_cookie()
        for entry, value in (('worker.agy', {'model': 'mark-agy', 'thinking': 'off'}),
                             ('slot.2', {'harness': 'agy', 'model': 'mark-agy', 'thinking': 'minimal'}),
                             ('worker.agy', {'model': 'mark-agy-medium', 'thinking': 'high'})):
            body = {'file': 'herdr', 'key': 'roles', 'entry': entry, 'value': value, 'version': '0' * 64}
            for action in ('preview', 'save'):
                self.assertEqual(400, self.write(action, body, cookie)[0], (action, entry, value))
        self.assert_unchanged()

    def test_a_write_makes_a_backup_first_and_changes_only_the_one_entry(self):
        # Defect: a write with no backup, a whole-object write that drops or moves other entries, or a diff that
        # shows the lines of another key.
        cookie = self.local_cookie()
        cases = ((self.claude, {'file': 'claude', 'key': 'theme', 'value': 'light'}, '"theme": "dark"',
                  '"theme": "light"'),
                 (self.herdr, {'file': 'herdr', 'key': 'roles', 'entry': 'worker.claude',
                               'value': {'model': 'mark-new', 'thinking': 'low'}},
                  '"model": "mark-worker",\n        "thinking": "high"',
                  '"model": "mark-new",\n        "thinking": "low"'))
        if 'claude' not in EDITION:
            cases = ((self.herdr, {'file': 'herdr', 'key': 'roles', 'entry': 'worker.pi',
                                   'value': {'model': 'mark-new', 'thinking': 'low'}},
                      '"model": "mark-pi"', '"model": "mark-new",\n        "thinking": "low"'),)
        for path, body, old, new in cases:
            status, answer = self.write('preview', body, cookie)
            self.assertEqual(200, status, path.name)
            self.assertEqual([], leaks(answer.decode()))
            preview = json.loads(answer)
            self.assertEqual(self.before[path], path.read_bytes())
            status, answer = self.write('save', {**body, 'version': preview['version']}, cookie)
            self.assertEqual(200, status, path.name)
            self.assertEqual([], leaks(answer.decode()))
            copies = backups(path)
            self.assertEqual(1, len(copies), path.name)
            self.assertEqual(self.before[path], copies[0].read_bytes())
            self.assertEqual(0o600, stat.S_IMODE(copies[0].stat().st_mode))
            # Each other entry stays byte-equal: the new file is the old text with the one entry changed.
            self.assertEqual(self.before[path].decode().replace(old, new), path.read_text())
            # A second save with the same version: the file changed after that preview.
            self.assertEqual(409, self.write('save', {**body, 'version': preview['version']}, cookie)[0])
            self.assertEqual(1, len(backups(path)))

    def test_a_write_without_the_login_session_or_with_another_origin_is_refused(self):
        # Defect: the CLI token, a missing cookie, a foreign Origin or no Origin can write a settings file.
        body = {'file': 'claude', 'key': 'theme', 'value': 'light'}
        cookie = self.local_cookie()
        for action in ('preview', 'save', 'skills/preview', 'skills/save'):
            self.assertEqual(401, self.write(action, body)[0], action)
            self.assertEqual(401, self.write(action, body, token=True)[0], action)
            self.assertEqual(403, self.write(action, body, cookie, origin='http://localhost:1')[0], action)
            self.assertEqual(403, self.write(action, body, cookie, origin=None)[0], action)
        self.assert_unchanged()


def skill_kit(folder):
    """A scratch kit with six skills (two of them with the folder name mark-twin) and the Walkr skill walkr (a
    template of the Walkr setup)."""
    kit = Path(folder).resolve()
    for place in ('skills/mark-linked', 'skills/mark-folder', 'skills/mark-other', 'skills/mark-plain',
                  'packages/mark-chain/pi-skills/mark-twin', 'packages/mark-chain/skills/mark-twin',
                  'packages/walkr/skills/walkr'):
        path = kit / place / 'SKILL.md'
        path.parent.mkdir(parents=True)
        path.write_text(f'---\nname: {path.parent.name}\ndescription: A scratch skill.\n---\n')
    return kit


def snapshot(folder):
    """{name: link text, or the names inside a real folder} of each entry of `folder`."""
    return {entry.name: os.readlink(entry) if entry.is_symlink() else sorted(os.listdir(entry))
            for entry in sorted(Path(folder).iterdir())}


@unittest.skipUnless({'claude', 'agy'} <= set(EDITION), 'this edition has no Claude Code or no agy')
class OffRecordSaveTests(unittest.TestCase):
    """The off record of a Save of Claude Code and agy rows, called in this process: a failed link step and a link in
    the folders of the record."""

    def setUp(self):
        server_modules()
        import configuratr_skills
        import configuratr_write
        self.skills, self.write = configuratr_skills, configuratr_write
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.kit = skill_kit(self.home / 'kit')
        self.config = {'configuratr': {'kit': str(self.kit)}}
        for place in ('.claude/skills', '.gemini/config/skills'):
            (self.home / place).mkdir(parents=True)
        (self.home / '.claude/skills/mark-linked').symlink_to(self.kit / 'skills/mark-linked')
        self.record = self.home / '.local/share/tenant-pi/skills-off.json'

    def save(self, *changes):
        body = {'changes': [{'skill': skill, 'harness': harness, 'on': on} for skill, harness, on in changes],
                'version': self.skills.read(self.config, self.home)['version']}
        return self.skills.save(self.config, body, self.home)

    def test_a_failed_link_step_leaves_only_the_done_changes_in_the_record(self):
        # Defect: the record keeps the change of a link step that failed, so the next install links back a skill that
        # Save did not turn on, or removes one that is still on.
        write_json(self.record, {'version': 1, 'claude': [], 'agy': ['mark-plain']})
        with unittest.mock.patch.object(self.skills.os, 'symlink', side_effect=PermissionError(13, 'denied')):
            answer = self.save(('skills/mark-linked', 'claude', False), ('skills/mark-plain', 'agy', True))
        self.assertIsNotNone(answer['error'])
        self.assertEqual({'version': 1, 'claude': ['mark-linked'], 'agy': ['mark-plain']},
                         json.loads(self.record.read_text()))

    def test_a_link_in_the_folders_of_the_record_writes_nothing_outside(self):
        # Defect: a link at ~/.local/share/tenant-pi lets Save write the record into another folder.
        outside = self.home / 'outside'
        outside.mkdir()
        self.record.parent.parent.mkdir(parents=True)
        self.record.parent.symlink_to(outside)
        with self.assertRaises(self.write.Refusal):
            self.save(('skills/mark-linked', 'claude', False))
        self.assertEqual([], os.listdir(outside))
        self.assertTrue((self.home / '.claude/skills/mark-linked').is_symlink())


class ConfiguratrSkillTests(LocalWrites, unittest.TestCase):
    """The skill boxes of the local address: Save removes or adds only a kit link (Claude Code, agy) or writes the
    skills list of the Pi settings with a backup copy; a locked row and a value outside the kit list write nothing."""

    def setUp(self):
        super().setUp()
        home = self.scratch.home
        self.kit = skill_kit(home / 'kit')
        self.claude, self.agy = home / '.claude' / 'skills', home / '.gemini' / 'config' / 'skills'
        self.agents = home / '.agents' / 'skills'
        for place in (self.claude, self.agy, self.agents):
            place.mkdir(parents=True)
        linked = self.kit / 'skills' / 'mark-linked'
        for place in (self.claude, self.agy, self.agents):
            (place / 'mark-linked').symlink_to(linked)
        # A real folder and a link to another place under the names of two kit skills.
        (self.claude / 'mark-folder').mkdir()
        (self.claude / 'mark-folder' / 'SKILL.md').write_text('---\nname: mark-folder\ndescription: Own.\n---\n')
        (home / 'elsewhere' / 'mark-other').mkdir(parents=True)
        (self.claude / 'mark-other').symlink_to(home / 'elsewhere' / 'mark-other')
        # The Walkr copy of the skill walkr, with its record.
        copy = (self.kit / 'packages/walkr/skills/walkr/SKILL.md').read_bytes()
        (self.claude / 'walkr').mkdir()
        (self.claude / 'walkr' / 'SKILL.md').write_bytes(copy)
        (home / '.claude' / '.walkr-setup.json').write_text(json.dumps(
            {'files': {'skills/walkr/SKILL.md': hashlib.sha256(copy).hexdigest()}}))
        self.pi = home / '.pi' / 'profiles' / 'tenant-pi' / 'settings.json'
        self.pi_data = {'defaultModel': SHOWN, 'env': {'MARK_ENV': HIDDEN['env']}, 'packages': ['npm:mark-package'],
                        'skills': ['-mark-keep/SKILL.md'], 'theme': 'dark'}
        self.pi_before = write_json(self.pi, self.pi_data)
        self.start()
        config = home / '.config/tenant-servr/config.json'
        config.write_text(json.dumps({**json.loads(config.read_text()), 'configuratr': {'kit': str(self.kit)}}))
        self.origin_local = f'http://127.0.0.1:{self.scratch.port}'
        self.cookie = self.local_cookie()
        status, _, page = request(self.scratch.port, '/configuratr', headers={'Cookie': self.cookie}, token=False)
        self.assertEqual(200, status)
        self.version = re.search(rb'data-version="([0-9a-f]{64})"', page).group(1).decode()
        self.places = {place: snapshot(place) for place in (self.claude, self.agy, self.agents)}

    def change(self, skill, harness, on):
        return {'skill': skill, 'harness': harness, 'on': on}

    def assert_nothing_written(self):
        self.assertEqual(self.places, {place: snapshot(place) for place in self.places})
        self.assertEqual(self.pi_before, self.pi.read_bytes())
        self.assertEqual([], backups(self.pi))

    @unittest.skipUnless('claude' in EDITION, 'this edition has no Claude Code')
    def test_a_link_save_removes_only_the_kit_link_and_a_locked_row_writes_nothing(self):
        # Defect: Save removes or replaces a Walkr copy, a real folder or a link to another place, a request with
        # such a row writes its other rows, or two kit skills with the same folder name link the first one and fail.
        for changes in ([self.change('packages/walkr/skills/walkr', 'claude', False)],
                        [self.change('skills/mark-folder', 'claude', True)],
                        [self.change('skills/mark-other', 'claude', True)],
                        [self.change('skills/mark-linked', 'claude', False),
                         self.change('skills/mark-other', 'claude', True)],
                        [self.change('packages/mark-chain/pi-skills/mark-twin', 'claude', True),
                         self.change('packages/mark-chain/skills/mark-twin', 'claude', True)]):
            for action in ('preview', 'save'):
                body = {'changes': changes, 'version': self.version}
                self.assertEqual(409, self.write(f'skills/{action}', body, self.cookie)[0], (action, changes))
        self.assert_nothing_written()
        linked = {'claude': self.claude, 'agy': self.agy}
        linked = {harness: place for harness, place in linked.items() if harness in EDITION}
        body = {'changes': [self.change('skills/mark-linked', harness, False) for harness in linked],
                'version': self.version}
        self.assertEqual(200, self.write('skills/preview', body, self.cookie)[0])
        self.assertEqual(self.places, {place: snapshot(place) for place in self.places})
        status, answer = self.write('skills/save', body, self.cookie)
        self.assertEqual(200, status)
        self.assertEqual([], json.loads(answer)['failed'])
        for place in self.places:
            if place not in linked.values():
                self.assertEqual(self.places[place], snapshot(place), place)
        for place in linked.values():
            expected = dict(self.places[place])
            del expected['mark-linked']
            self.assertEqual(expected, snapshot(place), place)
        self.assertEqual(self.pi_before, self.pi.read_bytes())

    def test_a_skill_outside_the_kit_list_or_a_path_value_writes_nothing(self):
        # Defect: the request names a place or a folder that the server then links, unlinks or writes.
        linked = self.kit / 'skills' / 'mark-linked'
        for skill in ('skills/mark-none', str(linked), str(self.claude / 'mark-linked'), '../skills/mark-linked',
                      'skills/./mark-linked', 'skills/mark-linked/', str(self.claude / 'mark-folder')):
            for harness, on in (('claude', False), ('agy', False), ('pi', False), ('claude', True)):
                body = {'changes': [self.change(skill, harness, on)], 'version': self.version}
                for action in ('preview', 'save'):
                    self.assertEqual(400, self.write(f'skills/{action}', body, self.cookie)[0], (action, skill))
        extra = {**self.change('skills/mark-linked', 'claude', False), 'place': str(self.claude)}
        for action in ('preview', 'save'):
            self.assertEqual(400, self.write(f'skills/{action}', {'changes': [extra], 'version': self.version},
                                             self.cookie)[0])
        self.assert_nothing_written()

    def test_a_pi_save_keeps_each_other_entry_and_makes_the_backup_first(self):
        # Defect: a Pi Save with no backup, or one that drops or moves another key or another entry of skills.
        body = {'changes': [self.change('skills/mark-linked', 'pi', False),
                            self.change('skills/mark-plain', 'pi', True)], 'version': self.version}
        status, answer = self.write('skills/save', body, self.cookie)
        self.assertEqual(200, status)
        self.assertEqual({('skills/mark-linked', False), ('skills/mark-plain', True)},
                         {(row['skill'], row['on']) for row in json.loads(answer)['rows']})
        copies = backups(self.pi)
        self.assertEqual(1, len(copies))
        self.assertEqual(self.pi_before, copies[0].read_bytes())
        self.assertEqual(0o600, stat.S_IMODE(copies[0].stat().st_mode))
        skills = json.loads(self.pi.read_text())['skills']
        # Each other key stays byte-equal, in its place: the new file is the old one with the new list. Each old entry
        # of the list stays, in its order.
        self.assertEqual(json.dumps({**self.pi_data, 'skills': skills}, indent=2) + '\n', self.pi.read_text())
        self.assertEqual(self.pi_data['skills'], [item for item in skills if item in self.pi_data['skills']])
        # The new list turns the two rows over and each other row stays, as the page reads the places of Pi.
        server_modules()
        import configuratr_page

        def pi_marks(entries):
            return {row['path']: row['links']['pi'] for row in configuratr_page.skills(
                self.kit, self.scratch.home, self.pi.parent, {**self.pi_data, 'skills': entries}, {}, {})}

        self.assertEqual({**pi_marks(self.pi_data['skills']), 'skills/mark-linked': False, 'skills/mark-plain': True},
                         pi_marks(skills))
        self.assertEqual(self.places, {place: snapshot(place) for place in self.places})



class EditionAgreementTests(unittest.TestCase):
    """Servr and the herdr skill read the same marker files: in each edition they name the same harnesses, so the
    page offers no harness that the herdr scripts refuse."""

    def test_servr_and_the_herdr_skill_name_the_same_harnesses(self):
        skill = Path(__file__).resolve().parents[1].joinpath(*edition.MARKERS).parent
        with tempfile.TemporaryDirectory() as temp:
            for markers in ((), ('harness_claude.py',), ('harness_agy.py',), ('harness_claude.py', 'harness_agy.py')):
                with self.subTest(markers=markers):
                    kit = Path(temp) / '-'.join(('kit',) + markers)
                    folder = kit.joinpath(*edition.MARKERS)
                    shutil.copytree(skill, folder.parent, ignore=shutil.ignore_patterns(
                        'tests', '__pycache__', 'harness_claude.py', 'harness_agy.py'))
                    for marker in markers:
                        (folder / marker).write_text('')
                    herdr = subprocess.run([sys.executable, '-B', '-c', 'import _common; print(*_common.EDITION_HARNESSES)'],
                                           cwd=folder, capture_output=True, text=True, timeout=60, check=True)
                    self.assertEqual(list(edition.harnesses(kit)), herdr.stdout.split())


class CoreEditionTests(unittest.TestCase):
    """The core edition: a kit of the server without the folders of Claude Code and agy. The page offers only Pi, and the
    server refuses each write for Claude Code or agy, also when a file of the home holds or names one."""

    def setUp(self):
        server_modules()
        import configuratr_page
        import configuratr_skills
        import configuratr_write
        self.page, self.skills, self.write = configuratr_page, configuratr_skills, configuratr_write
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.kit = skill_kit(self.home / 'kit')
        self.config = {'configuratr': {'kit': str(self.kit)}}
        core = self.home / 'core-kit'
        core.mkdir()
        patcher = unittest.mock.patch.object(edition, 'KIT', core)
        patcher.start()
        self.addCleanup(patcher.stop)
        home = self.home
        paths = {'claude': home / '.claude/settings.json', 'agy': home / '.gemini/antigravity-cli/settings.json',
                 'pi': home / '.pi/profiles/tenant-pi/settings.json', 'herdr': home / '.config/herdr-skill/models.json'}
        self.before = {
            paths['claude']: write_json(paths['claude'], {'model': SHOWN, 'theme': 'dark'}),
            paths['agy']: write_json(paths['agy'], {'model': SHOWN}),
            paths['pi']: write_json(paths['pi'], {'defaultModel': SHOWN, 'theme': 'dark'}),
            paths['herdr']: write_json(paths['herdr'], {'roles': {
                'worker': {'claude': {'model': 'mark-worker'}, 'pi': {'model': 'mark-pi'}},
                'reviewer': {'slots': {'1': {'harness': 'claude', 'model': 'mark-slot'}}}}}),
        }
        for place in ('.claude/skills', '.gemini/config/skills'):
            (home / place).mkdir(parents=True)
            (home / place / 'mark-linked').symlink_to(self.kit / 'skills/mark-linked')

    def test_a_slot_that_holds_a_harness_outside_the_edition_is_taken(self):
        # Defect: the page of the core hid a saved Claude Code or agy reviewer slot, and a Pi value or a removal of the
        # same slot number dropped it from the file; the preview showed its old value.
        files, home = self.write.paths(self.config, self.home)
        path = files['herdr']
        raw = write_json(path, {'roles': {'reviewer': {'slots': {
            '1': {'harness': 'claude', 'model': 'mark-slot'}, '3': {'harness': 'agy', 'model': 'mark-agy'}}}}})
        for entry in ('slot.1', 'slot.3'):
            for value in ({'harness': 'pi', 'model': 'mark-new'}, None):
                for action in (self.write.preview, self.write.save):
                    body = {'file': 'herdr', 'key': 'roles', 'entry': entry, 'value': value}
                    with self.subTest(entry=entry, value=value, action=action.__name__), \
                            self.assertRaises(self.write.Refusal) as caught:
                        token = self.write.version(path, raw)
                        action(files, home, {**body, 'version': token} if action is self.write.save else body)
                    self.assertEqual(409, caught.exception.status)
                    self.assertNotIn('mark-', str(caught.exception))
        self.assertEqual(raw, path.read_bytes())
        self.assertEqual([], backups(path))
        # A free slot takes a Pi value, so the refusal is of the taken slots only.
        free = {'file': 'herdr', 'key': 'roles', 'entry': 'slot.2', 'value': {'harness': 'pi', 'model': 'mark-new'}}
        self.assertTrue(self.write.save(files, home, {**free, 'version': self.write.version(path, raw)})['changed'])

    def test_a_write_for_a_harness_outside_the_edition_is_refused_and_writes_nothing(self):
        # Defect: a page of the core edition offers Claude Code or agy, or a request writes a settings file, a Herdr
        # entry or a skill link of them, because the file exists or names the harness.
        files, home = self.write.paths(self.config, self.home)
        for body in ({'file': 'claude', 'key': 'theme', 'value': 'light'},
                     {'file': 'agy', 'key': 'model', 'value': 'mark-other'},
                     {'file': 'herdr', 'key': 'roles', 'entry': 'worker.claude', 'value': {'model': 'mark-new'}},
                     {'file': 'herdr', 'key': 'roles', 'entry': 'slot.1',
                      'value': {'harness': 'claude', 'model': 'mark-new'}},
                     {'file': 'herdr', 'key': 'roles', 'entry': 'slot.2', 'value': {'harness': 'agy', 'model': 'x'}}):
            for action in (self.write.preview, self.write.save):
                with self.assertRaises(self.write.Refusal, msg=body) as caught:
                    action(files, home, {**body, 'version': '0' * 64} if action is self.write.save else body)
                self.assertEqual(400, caught.exception.status, body)
        version = self.skills.read(self.config, self.home)['version']
        for harness in ('claude', 'agy'):
            body = {'changes': [{'skill': 'skills/mark-linked', 'harness': harness, 'on': False}], 'version': version}
            for action in (self.skills.preview, self.skills.save):
                with self.assertRaises(self.write.Refusal, msg=harness):
                    action(self.config, body, self.home)
        for path, raw in self.before.items():
            self.assertEqual(raw, path.read_bytes(), path.name)
            self.assertEqual([], backups(path), path.name)
        for place in ('.claude/skills', '.gemini/config/skills'):
            self.assertTrue((self.home / place / 'mark-linked').is_symlink(), place)
        # A Pi write goes through, so the refusals above are not a refusal of each write.
        self.assertTrue(self.write.preview(files, home, {'file': 'pi', 'key': 'theme', 'value': 'light'})['changed'])
        # The page offers only the Pi column, so it draws no control that the server refuses.
        data = self.page.gather(self.config, self.page.Inventory(run=lambda kit, profile: {'items': {}, 'error': None}),
                                home=self.home)
        answer = self.page.inventory(self.skills.annotate(data, self.config, self.home), True)
        self.assertEqual(['pi'], [harness['id'] for harness in answer['harnesses']])
        self.assertEqual(['pi'], [block['harness'] for block in answer['settings']])
        self.assertEqual(['pi'], answer['choices']['herdrHarnesses'])
        self.assertEqual([], [skill['path'] for skill in answer['skills'] if set(skill['links']) != {'pi'}])
        self.assertEqual(['worker.pi'], [entry['entry'] for entry in answer['modelsFile']['current']])


    def test_the_core_page_shows_no_module_of_claude_code_or_agy_and_reads_none_of_their_skill_places(self):
        # Defect: the Modules block or the explanations of the core edition offer the agy or Claude Code module, or
        # the skills table lists ~/.claude/skills or ~/.gemini/config/skills of the home.
        write_json(self.kit / 'config/catalog.json', {'groups': [{'id': 'g', 'title': 'Group'}], 'items': [
            {'name': 'agy', 'group': 'g'}, {'name': 'claude-code-plugin', 'group': 'g'},
            {'name': 'claude-aws-plugins', 'group': 'g'},
            {'name': 'mark-module', 'group': 'g', 'when_on': 'Pi gets it. Claude Code gets it too. With agy too, agy gets it.'}]})
        read = []
        real_entries = self.page.entries

        def entries(folder):
            read.append(Path(folder))
            return real_entries(folder)
        with unittest.mock.patch.object(self.page, 'entries', entries):
            data = self.page.gather(self.config, self.page.Inventory(
                run=lambda kit, profile: {'items': {}, 'error': None}), home=self.home)
            self.skills.annotate(data, self.config, self.home)
        self.assertEqual([['mark-module']], [[row['name'] for row in group['items']] for group in data['groups']])
        self.assertEqual(['x-mark-module'], [one['id'] for one in data['explanations'] if one['id'].startswith('x-m')
                                             or one['name'] in ('agy', 'claude-code-plugin', 'claude-aws-plugins')])
        self.assertEqual(['x-mark-module'], [one['id'] for one in self.page.explanation_list(self.config, self.home)
                                             if one['name'] in ('agy', 'claude-code-plugin', 'claude-aws-plugins',
                                                                'mark-module')])
        self.assertEqual(['Pi gets it.'], [one['when_on'] for one in data['explanations'] if one['name'] == 'mark-module'])
        for place in ('.claude', '.gemini'):
            self.assertEqual([], [folder for folder in read if (self.home / place) in (folder, *folder.parents)], place)

# A slug of the artifactr slug rule (32 characters of letters, digits, _ and -) that no store of a test holds.
UNKNOWN_SLUG = 'markSnapshotSlug' + '0' * 16


def store_count(store):
    return len([path for path in store.iterdir() if not path.name.startswith('.')]) if store.is_dir() else 0


class ConfiguratrSnapshotRouteTests(LocalWrites, unittest.TestCase):
    """The snapshot write: the local address with a login session only. A refused request runs no upload; a save
    stays saved when its snapshot upload fails."""

    def setUp(self):
        super().setUp()
        self.pi = self.scratch.home / '.pi' / 'profiles' / 'tenant-pi' / 'settings.json'
        self.before = write_json(self.pi, {'defaultModel': SHOWN, 'theme': 'dark'})
        self.start()
        self.origin_local = f'http://127.0.0.1:{self.scratch.port}'

    def set_snapshot(self, slug):
        config = self.scratch.home / '.config/tenant-servr/config.json'
        data = json.loads(config.read_text())
        data['configuratr'] = {'snapshot': slug}
        config.write_text(json.dumps(data))

    def test_the_snapshot_route_is_refused_off_the_local_session_and_then_runs_no_upload(self):
        # Defect: a public request, a request with no session or with the CLI token runs the upload command. Each run
        # of the upload writes the record of the last snapshot in the state folder, so the record shows a run.
        record = self.scratch.state.with_name('configuratr-snapshot.json')
        cookie = self.session()
        status, _, _ = self.public('/api/configuratr/snapshot', 'POST', cookie=cookie, body=b'{}', headers={
            'Origin': self.origin, 'Content-Type': 'application/json'})
        self.assertEqual(404, status)
        self.assertEqual(401, self.write('snapshot', {})[0])
        self.assertEqual(401, self.write('snapshot', {}, token=True)[0])
        self.assertEqual(403, self.write('snapshot', {}, self.local_cookie(), origin='http://localhost:1')[0])
        self.assertFalse(record.exists())
        self.assertEqual(0, store_count(self.scratch.store))
        # The same request with the local session runs the upload: the record above can see a run. (The server of
        # the test has no Betterleaks on its PATH, so the scan of artifactr stops the upload: 502.)
        status, answer = self.write('snapshot', {}, self.local_cookie())
        self.assertIn(status, (200, 502), answer)
        self.assertTrue(record.exists())

    def test_a_save_with_a_failing_snapshot_upload_still_saves_and_says_that_the_snapshot_failed(self):
        # Defect: a failed upload undoes or fails the save of the edit form.
        self.set_snapshot(UNKNOWN_SLUG)
        cookie = self.local_cookie()
        body = {'file': 'pi', 'key': 'theme', 'value': 'light'}
        status, answer = self.write('preview', body, cookie)
        self.assertEqual(200, status, answer)
        status, answer = self.write('save', {**body, 'version': json.loads(answer)['version']}, cookie)
        self.assertEqual(200, status, answer)
        self.assertEqual(self.before.decode().replace('"dark"', '"light"'), self.pi.read_text())
        snapshot = json.loads(answer)['snapshot']
        self.assertFalse(snapshot['ok'])
        self.assertIsInstance(snapshot['reason'], str)
        self.assertEqual(0, store_count(self.scratch.store))


class ConfiguratrSnapshotUnitTests(unittest.TestCase):
    def test_a_get_of_the_page_on_each_address_runs_no_command(self):
        # Defect: the header of the other host runs artifactr (or another command) or reaches another host in a GET.
        servr_server, _ = server_modules()
        import artifactr_store
        import configuratr_page
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        env = {'HOME': str(home), 'XDG_CONFIG_HOME': str(home / 'config'), 'XDG_DATA_HOME': str(home / 'data'),
               'XDG_STATE_HOME': str(home / 'state')}
        with unittest.mock.patch.dict(os.environ, env):
            store = artifactr_store.store_dir()
            meta = artifactr_store.add_artifact(store, b'<meta name="configuratr-snapshot-time" '
                                                b'content="2026-01-02T03:04:05Z">', 'snap.html', 'text/html',
                                                'mark', None)
            other = 'https://' + '.'.join(('other', 'example', 'org')) + '/configuratr'
            config = {'configuratr': {'kit': str(inventory_kit(home / 'kit', 'raise SystemExit(9)\n')),
                                      'hosts': [{'name': 'mark-a', 'snapshot': meta['slug']},
                                                {'name': 'mark-b', 'url': other}],
                                      'snapshot': UNKNOWN_SLUG}}
            artifactr_store.config_path().parent.mkdir(parents=True)
            artifactr_store.config_path().write_text(json.dumps(config))
            inventory = configuratr_page.Inventory(run=lambda kit, profile: {'items': {}, 'error': None})
            self.addCleanup(inventory.stop)
            # No app build: the classic page, which draws the header with the other hosts.
            server = unittest.mock.Mock(configuratr=inventory, module_graph={}, app_manager=None)
            with unittest.mock.patch('subprocess.Popen', side_effect=AssertionError('a command ran')) as popen:
                for public in (None, 'https://' + '.'.join(('servr', 'example', 'org'))):
                    handler = unittest.mock.Mock(public=public, tailnet=None, server=server)
                    answer = servr_server.configuratr(handler, None)
                    self.assertEqual(200, answer.status, public)
                    # The header read the store: the link of the snapshot is on the page.
                    self.assertIn(f'/v/{meta["slug"]}'.encode(), answer.body)
            popen.assert_not_called()

    def test_the_upload_is_an_argument_list_and_a_bad_slug_runs_no_command(self):
        # Defect: the upload runs through a shell, or a slug that is not a slug of the store (one that starts with -
        # could become an option of artifactr) reaches the command.
        server_modules()
        import configuratr_snapshot
        calls = []

        def run(args, **options):
            calls.append((args, options))
            return unittest.mock.Mock(returncode=0, stdout=f'slug: {UNKNOWN_SLUG}\n')

        for slug in ('-x', '--help', '-' * 33, UNKNOWN_SLUG[:-1] + '/', ''):
            self.assertFalse(configuratr_snapshot.upload('/scratch/page.html', slug, run)[0], slug)
        self.assertEqual([], calls)
        self.assertEqual((True, UNKNOWN_SLUG, None),
                         configuratr_snapshot.upload('/scratch/page.html', UNKNOWN_SLUG, run))
        args, options = calls[0]
        self.assertIsInstance(args, list)
        self.assertFalse(options.get('shell'))
        self.assertIsNotNone(options.get('timeout'))
        self.assertEqual('--replace=' + UNKNOWN_SLUG, args[-1])

if __name__ == '__main__':
    sys.exit(unittest.main())

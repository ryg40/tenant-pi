"""The Configuratr page (/configuratr): a read-only view of the tenant-pi kit of the host that runs this server.

The page has five sections in this order: Modules, Settings, Skills, Models and Explanations.

- Modules: one block for each group of `config/catalog.json`, each item with its live state from
  `scripts/kit_inventory.py --kit <kit> --profile <profile> --json`. The inventory takes some seconds, so the server
  keeps its result for INVENTORY_SECONDS and the page shows the time of the reading.
- Settings: the keys of ALLOWED of three harness settings files: the Pi profile, Claude Code and agy. A key of the
  never-list (`blocked`) never shows, also inside the value of an allowed key. A missing or broken file shows as such.
- Skills: each SKILL.md of the kit with its description and a mark for each harness that loads that skill folder of
  the kit (see `skills`).
- Models: the default model and thinking level of each harness, then the role table of the Herdr skill and its
  reviewer slots 1 to 4.
- Explanations: one anchored section for each module and tool: the catalog text and the matching section of
  `docs/guides/modules.md`. The page script (web/configuratr.js) draws that Markdown with the Markdown renderer of
  the Chatr pages (web/chat-markdown.js); without the script it shows as text.

The kit is the folder of this server (three levels up). The profile is the one that the `pi` launcher of the kit in
`~/.local/bin` selects, else `PI_CODING_AGENT_DIR`, else `~/.pi/profiles/tenant-pi`. The optional object
`configuratr` of the servr config sets other ones: `{"kit": "<absolute path>", "profile": "<absolute path>"}`.
The page reads files and runs the inventory only. On the local address (`render` with `edit`), it adds an edit
control for each key of EDIT and for the Herdr role table; configuratr_write.py checks and writes such a change. There
it also draws a box for each harness cell of the skills table (configuratr_skills.py turns a skill on or off). The
public address shows no edit control. The keys `hosts` and `snapshot` of the same object name the other hosts of the
band and the snapshot of this page (configuratr_snapshot.py); the local page then has the snapshot button.

The app page of Configuratr reads the same data as JSON (`inventory`, with the edit facts on the local address only)
and one explanation at a time (`explanation_list`, `explanation`).

The page shows and writes only the harnesses of this edition of the kit (edition.harnesses): the core edition has
only Pi, so each part of Claude Code and agy stays out of the data, also when a file of the home names them.
Python 3 standard library only.
"""
import fnmatch
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import threading
import time

import edition
import last_result

CONFIG_KEY = 'configuratr'
DEFAULT_KIT = Path(__file__).resolve().parents[3]
DEFAULT_PROFILE = Path('~/.pi/profiles/tenant-pi')
# The second line of a launcher of the kit (scripts/kit_commands.py, LAUNCHER_MARK) and its profile line.
LAUNCHER_MARK = '# tenant-pi launcher: '
PROFILE_LINE = 'export PI_CODING_AGENT_DIR='
INVENTORY_SECONDS = 60
INVENTORY_TIMEOUT = 60
# The keys that show, for each harness settings file. Each other key stays out of the data of the page.
ALLOWED = {
    'pi': ('defaultProvider', 'defaultModel', 'defaultThinkingLevel', 'enabledModels', 'modelThinkingLevels',
           'packages', 'extensions', 'skills', 'defaultTools', 'theme'),
    'claude': ('model', 'alwaysThinkingEnabled', 'autoCompactWindow', 'enabledPlugins', 'theme', 'showTurnDuration'),
    'agy': ('model',),
}
# The keys of ALLOWED that the edit form of the local address changes, with their kind (see configuratr_write.py):
# ('text',), ('bool',), ('int', low, high), ('choice', values), ('list',) of texts, ('levels',) one entry of a
# {model: thinking level} object. The keys of READ_ONLY load code at the next start of a harness: no edit control.
READ_ONLY = frozenset(('packages', 'extensions', 'skills', 'enabledPlugins'))
LEVELS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
# The tool names that Pi 1.6.1 takes in defaultTools, each also as +name or -name: the built-in tools
# (allToolNames, dist/core/tools/index.js:19-28) and the tools of its built-in extensions (CODEMODE_TOOL_NAME,
# dist/extensions/codemode/tool.js:32; TOOL_SEARCH_TOOL_NAME, dist/extensions/tool-search/tool.js:12). Pi activates
# only a name of its tool registry (_applyToolLoadout, dist/core/agent-session.js:1244-1249), so a typo drops a tool
# with no error.
PI_TOOLS = ('read', 'bash', 'powershell', 'edit', 'write', 'grep', 'find', 'ls', 'codemode', 'tool_search')
EDIT = {
    'pi': {'defaultProvider': ('text',), 'defaultModel': ('text',), 'defaultThinkingLevel': ('choice', LEVELS),
           'enabledModels': ('list',), 'modelThinkingLevels': ('levels',), 'defaultTools': ('list', PI_TOOLS),
           'theme': ('choice', ('system', 'dark', 'light'))},
    'claude': {'model': ('text',), 'alwaysThinkingEnabled': ('bool',), 'autoCompactWindow': ('int', 100000, 10000000),
               'theme': ('choice', ('auto', 'dark', 'light', 'dark-daltonized', 'light-daltonized', 'dark-ansi',
                                    'light-ansi')),
               'showTurnDuration': ('bool',)},
    'agy': {'model': ('text',)},
}
assert all(set(EDIT[harness]) == set(ALLOWED[harness]) - READ_ONLY for harness in ALLOWED)
# The role table of the Herdr skill (spawn.py): roles.<role>.<harness> = {model, thinking?}, and the reviewer slots
# roles.reviewer.slots."1" to "4" = {harness, model, thinking?, account?}.
# The harnesses of the Herdr table are the harnesses of the edition (edition.harnesses), in the order pi, claude, agy.
HERDR_ROLES = ('coordinator', 'researcher', 'scout', 'worker', 'reviewer')
HERDR_SLOTS = ('1', '2', '3', '4')
# The thinking levels of the harness agy: AGY_EFFORT of packages/tenantext/skills/herdr/scripts/spawn.py:90 (the
# values of `agy --effort`). spawn.py resolve_agy refuses another level (line 812) and an agy model slug that ends
# with another effort (line 829). This copy is no import: spawn.py loads the Herdr skill helpers at import.
AGY_EFFORT = ('low', 'medium', 'high', 'xhigh', 'max')
# The never-list: these key names, and each key name that holds one of NEVER_WORDS, at any depth.
NEVER_KEYS = frozenset(('env', 'hooks', 'permissions'))
NEVER_WORDS = re.compile(r'key|token|secret|password|auth|header', re.IGNORECASE)
# The user and password part of an address in a string value, up to the last @ of the authority: it goes out as "***@".
URL_LOGIN = re.compile(r'(?<=://)[^/?#\s]+@')
PI_MODEL_KEYS = frozenset(('defaultProvider', 'defaultModel', 'defaultThinkingLevel', 'enabledModels',
                           'modelThinkingLevels'))
SECTIONS = (('modules', 'Modules'), ('settings', 'Settings'), ('skills', 'Skills'), ('models', 'Models'),
            ('explanations', 'Explanations'))
# Each harness that the page knows, with its label. The edition decides which of them the page uses.
HARNESS_LABELS = {'pi': 'Pi', 'claude': 'Claude Code', 'agy': 'agy'}
# The short label of the narrow page, and for the role cells of the Herdr table the thinking levels that spawn.py runs as
# given and the level that it runs a lower one as (Claude Code: off and minimal run as low; agy refuses them).
HARNESS_FACTS = {'pi': {'short': 'Pi', 'levels': LEVELS, 'lowest': None},
                 'claude': {'short': 'CC', 'levels': LEVELS[2:], 'lowest': 'low'},
                 'agy': {'short': 'agy', 'levels': AGY_EFFORT, 'lowest': None}}
# The explanations of the tools that are not an item of the catalog: (id, title, text, guide section, harness or None).
TOOLS = (
    ('claude-code', 'Claude Code', 'The Claude Code command of Anthropic. Its user settings file is '
     '`~/.claude/settings.json`; the kit links its skills into `~/.claude/skills`.', 'claude-code', 'claude'),
    ('other-skills', 'Other kit skills', 'Skills of the kit that belong to no item of the catalog.', None, None),
)
# The column order of the skills table.
SKILL_ORDER = ('claude', 'pi', 'agy')


def skill_harnesses():
    """The harnesses of the edition in the column order of the skills table."""
    kept = edition.harnesses()
    return tuple(harness for harness in SKILL_ORDER if harness in kept)


def not_in_edition(harness):
    """The refusal of a write for a harness that this page knows and this edition of the kit leaves out."""
    return (f'{HARNESS_LABELS[harness]} is not in this edition of the kit. This page writes only for: '
            f'{", ".join(HARNESS_LABELS[one] for one in edition.harnesses())}.')


def blocked(name):
    """True for a key name of the never-list."""
    return not isinstance(name, str) or name.lower() in NEVER_KEYS or NEVER_WORDS.search(name) is not None


def scrub(value):
    """`value` without each key of the never-list, at any depth, and without the login part of an address."""
    if isinstance(value, dict):
        return {name: scrub(item) for name, item in value.items() if not blocked(name)}
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, str):
        return URL_LOGIN.sub('***@', value)
    return value


# ---------------------------------------------------------------------------
# The places
# ---------------------------------------------------------------------------
def launcher_profile(home):
    """The profile that the `pi` launcher of the kit selects: its `PI_CODING_AGENT_DIR` line, or None. The installer
    links `~/.local/bin/pi` to the launcher of the last profile that it set up; the second line of a launcher of the kit
    starts with LAUNCHER_MARK."""
    path = home / '.local' / 'bin' / 'pi'
    try:
        if not path.is_file():
            return None
        with path.open('rb') as stream:
            lines = stream.read(16384).decode('utf-8', 'replace').splitlines()
    except OSError:
        return None
    if len(lines) < 2 or not lines[1].startswith(LAUNCHER_MARK):
        return None
    for line in lines:
        if line.startswith(PROFILE_LINE):
            try:
                words = shlex.split(line[len(PROFILE_LINE):])
            except ValueError:
                return None
            return Path(words[0]) if len(words) == 1 and os.path.isabs(words[0]) else None
    return None


def places(config, home=None, env=None):
    """{'kit', 'profile', 'home', 'note'}: the paths of the page. `config` is the servr config object or None. A value
    of the `configuratr` object that is not an absolute path is not used, and `note` says so. With no profile there,
    the profile is that of the `pi` launcher (launcher_profile), else an absolute PI_CODING_AGENT_DIR of `env`, else
    DEFAULT_PROFILE. `env` is the environment of this server for its own home, and empty for a given `home`."""
    env = (os.environ if home is None else {}) if env is None else env
    home = Path(home or Path.home())
    agent_dir = env.get('PI_CODING_AGENT_DIR', '')
    profile = launcher_profile(home) or (Path(agent_dir) if os.path.isabs(agent_dir) else None) \
        or home / DEFAULT_PROFILE.relative_to('~')
    kit, notes = DEFAULT_KIT, []
    section = (config or {}).get(CONFIG_KEY)
    if section is not None and not isinstance(section, dict):
        notes.append(f'The config key {CONFIG_KEY} is not an object; the page uses the default paths.')
        section = {}
    for name in ('kit', 'profile'):
        value = (section or {}).get(name)
        if value is None:
            continue
        if isinstance(value, str) and os.path.isabs(os.path.expanduser(value)):
            path = Path(os.path.expanduser(value))
            kit, profile = (path, profile) if name == 'kit' else (kit, path)
        else:
            notes.append(f'{CONFIG_KEY}.{name} is not an absolute path; the page uses the default.')
    return {'kit': kit, 'profile': profile, 'home': home, 'note': ' '.join(notes)}


def settings_files(where):
    home = where['home']
    return {'pi': where['profile'] / 'settings.json', 'claude': home / '.claude' / 'settings.json',
            'agy': home / '.gemini' / 'antigravity-cli' / 'settings.json'}


def models_file(home, xdg=None):
    """The role models of the Herdr skill, at the place of its spawn.py: under `xdg` (the value of XDG_CONFIG_HOME)
    when it is an absolute path, else under <home>/.config."""
    base = xdg if isinstance(xdg, str) and os.path.isabs(xdg) else str(Path(home) / '.config')
    return Path(base) / 'herdr-skill' / 'models.json'


def shown_path(path, home):
    """`path` with the home folder as ~."""
    try:
        return '~/' + str(Path(path).relative_to(home))
    except ValueError:
        return str(path)


def read_json(path):
    """(object, state): state is 'ok', 'missing' or 'not valid'. Only a JSON object is valid."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None, 'missing'
    except (OSError, ValueError):
        return None, 'not valid'
    return (data, 'ok') if isinstance(data, dict) else (None, 'not valid')


# ---------------------------------------------------------------------------
# The inventory: one run of kit_inventory.py, refreshed in the background after INVENTORY_SECONDS
# ---------------------------------------------------------------------------
class Inventory:
    """The result of the last inventory run. Answers from the last result and refreshes it in the background after
    INVENTORY_SECONDS, with one run at a time and no lock held during the run."""

    def __init__(self, run=None, *, ttl=INVENTORY_SECONDS, monotonic=time.monotonic, wall=time.time):
        self.lock = threading.Lock()
        self.run = run or run_inventory
        self._ttl = ttl
        self._monotonic = monotonic
        self._wall = wall
        self._key = None
        self._cache = None
        self._stopped = False

    def _entry(self, kit, profile):
        key = (str(kit), str(profile))
        with self.lock:
            if self._cache is None or self._key != key:
                old = self._cache
                self._key = key
                self._cache = last_result.LastResult(
                    lambda: self._run_once(kit, profile),
                    self._ttl,
                    wait_timeout=INVENTORY_TIMEOUT + 5,
                    fallback_error='The inventory did not finish.',
                    monotonic=self._monotonic,
                    wall=self._wall,
                )
                if self._stopped:
                    self._cache.stop()
                if old is not None:
                    old.stop()
            return self._cache

    def _run_once(self, kit, profile):
        result = self.run(kit, profile)
        error = result.get('error')
        if error:
            return False, None, error
        return True, result.get('items') or {}, None

    def read(self, kit, profile):
        """{'items': {name: item}, 'time': <UTC text and age>, 'error': <text or None>, 'age': <seconds>}."""
        snap = self._entry(kit, profile).read()
        age_text = last_result.format_age(snap.age)
        stamp = f'{last_result.utc_text(snap.wall_time)} ({age_text})'
        if snap.refreshing:
            stamp += ', refreshing'
        if snap.has_value:
            error = (f'Refresh failed; showing the last result ({age_text}): {snap.error}'
                     if snap.error else None)
            return {'items': snap.value, 'time': stamp, 'error': error, 'age': snap.age}
        return {'items': {}, 'time': stamp, 'error': snap.error, 'age': snap.age}

    def stop(self):
        with self.lock:
            self._stopped = True
            cache = self._cache
        if cache is not None:
            cache.stop()


def run_inventory(kit, profile):
    script = Path(kit) / 'scripts' / 'kit_inventory.py'
    if not script.is_file():
        return {'items': {}, 'error': 'The kit has no scripts/kit_inventory.py.'}
    try:
        done = subprocess.run([sys.executable, '-B', str(script), '--kit', str(kit), '--profile', str(profile),
                               '--json'], capture_output=True, text=True, timeout=INVENTORY_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {'items': {}, 'error': f'The inventory did not end in {INVENTORY_TIMEOUT} seconds.'}
    except OSError as error:
        return {'items': {}, 'error': f'The inventory did not start ({type(error).__name__}).'}
    # A fixed text with the exit status: no byte of the output of the child goes to the page.
    if done.returncode != 0:
        return {'items': {}, 'error': f'The inventory failed with exit status {done.returncode}.'}
    try:
        items = json.loads(done.stdout)['items']
        return {'items': {item['name']: item for item in items if isinstance(item, dict) and 'name' in item},
                'error': None}
    except (ValueError, KeyError, TypeError):
        return {'items': {}, 'error': 'The inventory printed no valid JSON.'}


def text_value(value):
    """A string of the inventory, scrubbed, or None. Each other value (an object, a list, a number) is dropped."""
    return scrub(value) if isinstance(value, str) else None


def item_state(item):
    """A short state word and its class: on, off, partial, not installed, installed or unknown."""
    if not item:
        return 'unknown', 'unknown'
    installed, active = item.get('installed'), item.get('active')
    if installed == 'partial':
        return 'partial', 'partial'
    if installed is False and not active:
        return 'not installed', 'absent'
    if active is True:
        return 'on', 'on'
    if active is False:
        return 'off', 'off'
    return 'installed', 'on'


# ---------------------------------------------------------------------------
# The module guide and the explanations
# ---------------------------------------------------------------------------
def slug(title):
    """The anchor of a heading, as GitHub makes it."""
    text = re.sub(r'[^\w\- ]', '', title.strip().lower())
    return text.replace(' ', '-')


def guide_sections(text):
    """{anchor: Markdown of the heading and its body up to the next heading of the same or a higher level}."""
    lines = text.splitlines()
    heads, fence = [], False
    for number, line in enumerate(lines):
        if line.lstrip().startswith(('```', '~~~')):
            fence = not fence
        match = None if fence else re.match(r'(#{1,6})\s+(.*)', line)
        if match:
            heads.append((number, len(match.group(1)), match.group(2)))
    out = {}
    for place, (number, level, title) in enumerate(heads):
        end = next((other for other, other_level, _ in heads[place + 1:] if other_level <= level), len(lines))
        out.setdefault(slug(title), '\n'.join(lines[number:end]).strip())
    return out


def guide_bullets(text, name):
    """The list items of the guide whose first sentence names `name` in code, as Markdown."""
    found, current = [], None
    for line in text.splitlines() + ['']:
        if line.startswith('- '):
            if current:
                found.append(current)
            current = [line]
        elif current and line.startswith('  ') and line.strip():
            current.append(line)
        else:
            if current:
                found.append(current)
            current = None
    mark = f'`{name}`'
    return '\n'.join('\n'.join(item) for item in found if mark in re.split(r'[.:]\s', item[0], maxsplit=1)[0])


def guide_part(item, sections, text):
    docs = str(item.get('docs') or '')
    anchor = docs.split('#', 1)[1] if docs.startswith('docs/guides/modules.md#') else None
    if anchor and anchor in sections:
        return sections[anchor]
    if item['name'] in sections:
        return sections[item['name']]
    return guide_bullets(text, item['name'])


def explanations(catalog, guide):
    """[{id, title, name, description, when_on, when_off, needs, docs, guide}] for each item of the catalog in its
    order, then TOOLS."""
    sections = guide_sections(guide)
    out = []
    for item in catalog.get('items', []):
        needs = item.get('needs')
        out.append({'id': 'x-' + item['name'], 'name': item['name'], 'title': item.get('title') or item['name'],
                    'description': item.get('description') or '', 'when_on': item.get('when_on') or '',
                    'when_off': item.get('when_off') or '',
                    'needs': ', '.join(needs) if isinstance(needs, list) else str(needs or ''),
                    'docs': item.get('docs') or '', 'guide': guide_part(item, sections, guide)})
    kept = edition.harnesses()
    for name, title, description, section, harness in TOOLS:
        if harness is not None and harness not in kept:
            continue
        out.append({'id': 'x-' + name, 'name': name, 'title': title, 'description': description, 'when_on': '',
                    'when_off': '', 'needs': '', 'docs': '', 'guide': sections.get(section, '') if section else ''})
    return out


# ---------------------------------------------------------------------------
# The skills
# ---------------------------------------------------------------------------
def skill_files(kit):
    """Each SKILL.md under skills/ and under packages/*/skills or packages/*/pi-skills of the kit."""
    roots = [kit / 'skills'] + sorted(path for package in sorted((kit / 'packages').glob('*'))
                                      for path in (package / 'skills', package / 'pi-skills'))
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for folder, names, files in os.walk(root):
            names[:] = sorted(name for name in names if not name.startswith('.') and name != 'node_modules')
            if 'SKILL.md' in files:
                found.append(Path(folder) / 'SKILL.md')
    return found


def front_matter(path):
    """(name, description) of the front matter of a SKILL.md; the folder name when it has no name."""
    try:
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return path.parent.name, ''
    match = re.match(r'---\r?\n(.*?)\r?\n---', text, re.DOTALL)
    fields, key = {}, None
    for line in (match.group(1).splitlines() if match else []):
        top = re.match(r'([A-Za-z_-]+):\s*(.*)', line)
        if top:
            key = top.group(1)
            fields[key] = top.group(2).strip()
        elif key and line.startswith((' ', '\t')):
            fields[key] = (fields[key] + ' ' + line.strip()).strip()
    description = re.sub(r'^[>|][-+]?\s*', '', fields.get('description', '')).strip().strip('"\'')
    return fields.get('name', '').strip('"\'') or path.parent.name, description


# The skills of the module walkr (SKILL_NAMES of packages/walkr/src/setup.js). Their kit folders are templates: the
# Walkr setup writes a rendered copy to <base>/skills/<name> for the bases ~/.claude and ~/.agents and records the
# SHA-256 of each copy in <base>/.walkr-setup.json; the agy step of the full edition links ~/.gemini/config/skills/<name> to
# the copy in ~/.agents/skills.
WALKR_SKILLS = ('walkr', 'walkr-compare', 'walkr-feedback', 'walkr-wayfinder', 'walkr-grill-me')
WALKR_PLACEHOLDER = re.compile(r'\{\{(?:LOCAL_COMPARE_COMMAND|LOCAL_FEEDBACK_COMMAND|REPOSITORY)\}\}')
# Pi: a package source that is not a local path.
NON_LOCAL = re.compile(r'(npm:|git:|github:|https?:|ssh:|builtin:)')


def real(path):
    """The real path of `path` (the links of the path itself), or None when it does not exist or loops."""
    try:
        return Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def entries(folder):
    """The paths of the entries of `folder`, by name; none when it is not a folder."""
    try:
        return [Path(folder) / name for name in sorted(os.listdir(folder))]
    except OSError:
        return []


def walkr_copy(place, skill, walkr):
    """True when the real folder `place` is the copy of the kit skill folder `skill` that the Walkr setup of the kit
    writes: <base>/skills/<name> of a Walkr skill, a SKILL.md with the SHA-256 that <base>/.walkr-setup.json records
    for it, and, when the template of the kit has a placeholder, the Walkr folder of the kit (`walkr`, the real path
    of <kit>/packages/walkr or None) in its text."""
    if (place.name not in WALKR_SKILLS or walkr is None or skill != walkr / 'skills' / place.name
            or place.parent.name != 'skills'):
        return False
    record, _ = read_json(place.parent.parent / '.walkr-setup.json')
    files = (record or {}).get('files')
    copy_file = place / 'SKILL.md'
    try:
        if copy_file.is_symlink():
            return False
        copy, template = copy_file.read_bytes(), (skill / 'SKILL.md').read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return False
    if not isinstance(files, dict) or files.get(f'skills/{place.name}/SKILL.md') != hashlib.sha256(copy).hexdigest():
        return False
    return WALKR_PLACEHOLDER.search(template) is None or os.fsencode(str(walkr)) in copy


def is_kit_skill(target, skill, walkr):
    """True when `target`, the real path of a skill place (`real` of the entry), is the kit skill folder `skill` (a
    real path): a link (or the folder itself) whose own target is that folder, or a Walkr copy of it (`walkr_copy`).
    Links inside the target are not followed."""
    return target is not None and (target == skill or walkr_copy(target, skill, walkr))


def discovered(root, skill):
    """True when Pi finds the skill folder `skill` below the real folder `root` (a skill folder or a folder of skill
    folders): each folder between them is visible and holds no SKILL.md."""
    if skill == root:
        return True
    try:
        steps = skill.relative_to(root).parts
    except ValueError:
        return False
    folder = root
    for name in steps[:-1]:
        if (folder / 'SKILL.md').is_file():
            return False
        folder = folder / name
        if name.startswith('.') or name == 'node_modules':
            return False
    return not (folder / 'SKILL.md').is_file() and not steps[-1].startswith('.')


def pattern_values(skill_file, root):
    """(values for a glob, values for an exact path) of a SKILL.md for a Pi filter, relative to `root` (the base of
    the filter), as `targets` of scripts/kit_inventory.py."""
    rel = posix_relative(skill_file, root)
    folder = skill_file.parent
    folder_rel = posix_relative(folder, root)
    exact = {rel, str(skill_file), folder_rel, str(folder)} - {None}
    return exact | {'SKILL.md', folder.name}, exact


def posix_relative(path, root):
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return None


def filter_loads(patterns, skill_file, root, delta=False):
    """True when the filter list `patterns` of Pi loads `skill_file`: plain entries include (none means all), then
    `!` excludes, `+` adds back and `-` removes; with `delta` (an entry with `autoload: false`) the last match wins.
    A glob matches with fnmatch, so `*` also matches a `/`."""
    globs, exact = pattern_values(skill_file, root)
    patterns = [pattern for pattern in patterns if isinstance(pattern, str) and pattern]

    def glob(pattern):
        pattern = pattern.removeprefix('./')
        return any(fnmatch.fnmatchcase(value, pattern) for value in globs)

    def same(pattern):
        return pattern.removeprefix('./') in exact

    if delta:
        on = False
        for pattern in patterns:
            body = pattern[1:] if pattern[0] in '!+-' else pattern
            if same(body) if pattern[0] in '+-' else glob(body):
                on = pattern[0] not in '!-'
        return on
    if not patterns:
        return False  # An empty list loads none of the type.
    includes = [pattern for pattern in patterns if pattern[0] not in '!+-']
    on = (not includes or any(glob(pattern) for pattern in includes)) and not any(
        glob(pattern[1:]) for pattern in patterns if pattern[0] == '!')
    on = on or any(same(pattern[1:]) for pattern in patterns if pattern[0] == '+')
    return on and not any(same(pattern[1:]) for pattern in patterns if pattern[0] == '-')


def local_path(text, base, home):
    """A local path of Pi settings: `~` is `home`, a relative path starts at `base`."""
    text = text.strip()
    if text == '~' or text.startswith('~/'):
        text = str(home) + text[1:]
    return Path(text) if os.path.isabs(text) else Path(base) / text


def package_roots(profile, home, packages):
    """[(entry, package root, [real skill roots])] of each local package entry of the Pi settings. The skill roots
    are the non-glob entries of `pi.skills` of its package.json, else its folder `skills`."""
    out, seen = [], set()
    for entry in packages if isinstance(packages, list) else []:
        source = entry if isinstance(entry, str) else entry.get('source') if isinstance(entry, dict) else None
        if not isinstance(source, str) or NON_LOCAL.match(source.strip()):
            continue
        root = local_path(source, profile, home)
        # Pi keeps only the first entry of each package (the normalized path); a later entry of it does nothing.
        if os.path.normpath(root) in seen:
            continue
        seen.add(os.path.normpath(root))
        if not root.is_dir():
            continue
        manifest, _ = read_json(root / 'package.json')
        pi = (manifest or {}).get('pi') if isinstance((manifest or {}).get('pi'), dict) else None
        filtered = isinstance(entry, dict) and isinstance(entry.get('skills'), list)
        folders = pi.get('skills') if pi is not None else None
        if pi is not None and folders is None and not isinstance(entry, dict):
            continue  # A manifest that leaves out the skills offers none.
        if not isinstance(folders, list) or (filtered and not folders):
            folders = ['skills']
        roots = [real(root / folder) for folder in folders
                 if isinstance(folder, str) and not re.search(r'[*?]', folder)]
        out.append((entry, root, [one for one in roots if one is not None]))
    return out


def skills_part(patterns, profile, home):
    """(plain, overrides) of the `skills` list `patterns` of the Pi settings: the real targets of its plain entries,
    and its `!`, `+` and `-` entries."""
    patterns = [one for one in patterns if isinstance(one, str) and one] if isinstance(patterns, list) else []
    plain = [real(local_path(text, profile, home)) for text in patterns
             if text[0] not in '!+-' and not re.search(r'[*?]', text)]
    return [one for one in plain if one is not None], [one for one in patterns if one[0] in '!+-']


def pi_places(profile, home, settings):
    """The skill places that the Pi profile reads, for `pi_loads`: (profile, auto, plain, packages, overrides). `auto`
    holds (base, entry, real path of the entry) for each entry of <profile>/skills and ~/.agents/skills, `plain` the
    real targets of the plain entries of the `skills` list, `packages` the result of `package_roots`, `overrides`
    the `!`, `+` and `-` entries of the `skills` list."""
    agents = Path(home) / '.agents'
    auto = [(Path(base), entry, real(entry))
            for base, folder in ((profile, Path(profile) / 'skills'), (agents, agents / 'skills'))
            for entry in entries(folder)]
    plain, overrides = skills_part(settings.get('skills'), profile, home)
    return (Path(profile), auto, plain, package_roots(profile, home, settings.get('packages')), overrides)


def pi_loads(skill, view, walkr):
    """True when the Pi profile loads the kit skill folder `skill` (a real path) from a place of `view`
    (`pi_places`): an entry of <profile>/skills or ~/.agents/skills (a link to the folder or a Walkr copy, see
    `is_kit_skill`) or a plain entry of the `skills` list, that the overrides of that list leave on, or a local
    package entry with the folder below a skill root of the package that the filter of the entry keeps."""
    return pi_top_loads(skill, view, walkr) or pi_package_loads(skill, view)


def pi_top_places(skill, view, walkr):
    """[(base, skill folder as Pi finds it, 'auto' or 'plain')] of the places of the top level of `view` that find the
    kit skill folder `skill`, before the overrides: each auto entry that holds it, and the folder itself for a plain
    entry."""
    profile, auto, plain, _, _ = view
    found = [(base, entry, 'auto') for base, entry, target in auto if is_kit_skill(target, skill, walkr)]
    if any(target == skill / 'SKILL.md' or (target.is_dir() and discovered(target, skill)) for target in plain):
        found.append((profile, skill, 'plain'))
    return found


def pi_top_loads(skill, view, walkr):
    """True when a place of the top level (`pi_top_places`) loads the kit skill folder `skill`. Pi applies the `!`,
    `+` and `-` entries of the `skills` list to the files of its plain entries too, relative to the profile."""
    overrides = view[4]
    return any(filter_loads(['*'] + overrides, folder / 'SKILL.md', base)
               for base, folder, _ in pi_top_places(skill, view, walkr))


def pi_package_loads(skill, view):
    """True when a local package entry of `view` loads the kit skill folder `skill`: the folder is below a skill root
    of the package, and the filter of the entry keeps it."""
    for entry, root, roots in view[3]:
        if not any(discovered(skill_root, skill) for skill_root in roots):
            continue
        delta = isinstance(entry, dict) and entry.get('autoload') is False
        if not isinstance(entry, dict) or not isinstance(entry.get('skills'), list):
            if not delta:
                return True
            continue
        # The filter matches the path below the package root as Pi finds it, not the real path.
        rel = posix_relative(skill, real(root) or root)
        if filter_loads(entry['skills'], (root / rel if rel else skill) / 'SKILL.md', root, delta):
            return True
    return False


def skills(kit, home, profile, pi_settings, catalog, manifest):
    """[{name, description, path, links: {claude, pi, agy}, explain}] for each SKILL.md of the kit, with a mark for
    each harness of the edition (`skill_harnesses`). A mark is true only when a skill place that the harness reads
    holds the skill folder of the kit (see `is_kit_skill`): an entry of ~/.claude/skills for Claude Code, of
    ~/.gemini/config/skills for agy, and for Pi the places of `pi_loads`."""
    home = Path(home)
    harnesses = skill_harnesses()
    pi_view = pi_places(profile, home, pi_settings or {})
    # Each place resolves once per request, not once for each kit skill.
    walkr = real(Path(kit) / 'packages' / 'walkr')
    found = {harness: [real(entry) for entry in entries(folder)] for harness, folder in (
        ('claude', home / '.claude' / 'skills'), ('agy', home / '.gemini' / 'config' / 'skills'))
        if harness in harnesses}
    items = {item['name'] for item in catalog.get('items', [])}
    owners = []
    for name, component in (manifest.get('components') or {}).items():
        source = (component.get('source') or {}).get('path')
        if not isinstance(source, str):
            continue
        for skill in (component.get('resources') or {}).get('skills') or []:
            owners.append((f'{source}/{str(skill).removesuffix("/SKILL.md")}', name))
        owners.append((source, name))
    # The longest path first: a skill entry of a component wins over the package folder of another one.
    owners.sort(key=lambda owner: -len(owner[0]))
    out = []
    for path in skill_files(kit):
        name, description = front_matter(path)
        folder = path.parent.relative_to(kit).as_posix()
        skill = real(path.parent) or path.parent
        owner = (name if name in items else
                 next((component for prefix, component in owners
                       if component in items and (folder == prefix or folder.startswith(prefix + '/'))), None))
        links = {harness: pi_loads(skill, pi_view, walkr) if harness == 'pi' else
                 any(is_kit_skill(target, skill, walkr) for target in found[harness]) for harness in harnesses}
        out.append({'name': name, 'description': description, 'path': folder, 'links': links,
                    'explain': 'x-' + (owner or 'other-skills')})
    return out


# ---------------------------------------------------------------------------
# The data of the page
# ---------------------------------------------------------------------------
def settings_block(harness, path, home):
    data, state = read_json(path)
    shown = [] if data is None else [{'key': key, 'value': scrub(data[key])} for key in ALLOWED[harness]
                                     if key in data and not blocked(key)]
    block = {'harness': harness, 'label': HARNESS_LABELS[harness], 'path': shown_path(path, home), 'state': state,
             'keys': shown}
    if harness == 'claude':
        # modelSettings.<model>.autoCompactWindow wins over the top-level key for that model. Only the count shows.
        models = (data or {}).get('modelSettings')
        block['compactModels'] = sum(1 for value in (models.values() if isinstance(models, dict) else ())
                                     if isinstance(value, dict) and 'autoCompactWindow' in value)
    return block


def settings_explain(harness, key):
    if harness == 'pi':
        return 'x-model-routing' if key in PI_MODEL_KEYS else 'x-core'
    return 'x-claude-code' if harness == 'claude' else 'x-agy'


def model_rows(blocks, home, xdg=None):
    values = {block['harness']: {row['key']: row['value'] for row in block['keys']} for block in blocks}
    pi, claude, agy = values.get('pi', {}), values.get('claude', {}), values.get('agy', {})
    provider, model = pi.get('defaultProvider'), pi.get('defaultModel')
    pi_model = f'{provider}/{model}' if provider and model and not str(model).startswith(f'{provider}/') else model
    thinking = claude.get('alwaysThinkingEnabled')
    defaults = {
        'pi': {'model': pi_model, 'thinking': pi.get('defaultThinkingLevel'), 'explain': 'x-model-routing'},
        'claude': {'model': claude.get('model'), 'thinking': None if thinking is None else (
            'always on' if thinking else 'off'), 'explain': 'x-claude-code'},
        'agy': {'model': agy.get('model'), 'thinking': None, 'explain': 'x-agy'},
    }
    kept = edition.harnesses()
    rows = [{'source': 'Harness default', 'role': '', 'harness': HARNESS_LABELS[harness], **defaults[harness]}
            for harness in kept]
    # An entry of a harness that the page knows and the edition leaves out stays out of the rows.
    left_out = set(HARNESS_LABELS) - set(kept)
    path = models_file(home, xdg)
    data, state = read_json(path)
    roles = (data or {}).get('roles')
    slots, current = [], {}
    for role, harnesses in (roles.items() if isinstance(roles, dict) else ()):
        for harness, entry in (harnesses.items() if isinstance(harnesses, dict) else ()):
            if not isinstance(entry, dict) or blocked(str(role)) or blocked(str(harness)):
                continue
            if role == 'reviewer' and harness == 'slots':
                slots = [(str(number), slot) for number, slot in entry.items() if isinstance(slot, dict)
                         and not (isinstance(slot.get('harness'), str) and slot['harness'] in left_out)]
                continue
            if harness in left_out:
                continue
            rows.append({'source': 'Herdr role', 'role': str(role), 'harness': HARNESS_LABELS.get(harness, harness),
                         'model': text_value(entry.get('model')), 'thinking': text_value(entry.get('thinking')),
                         'explain': 'x-herdr'})
            current[f'{role}.{harness}'] = {'model': rows[-1]['model'], 'thinking': rows[-1]['thinking']}
    # Slot 1 wins over roles.reviewer.<harness> for the same harness (and Claude account); slots 2 to 4 are extra
    # reviewer inputs.
    for number, slot in sorted(slots, key=lambda pair: pair[0]):
        harness = text_value(slot.get('harness'))
        rows.append({'source': 'Herdr reviewer slot', 'role': f'reviewer slot {number}',
                     'harness': HARNESS_LABELS.get(harness, harness), 'model': text_value(slot.get('model')),
                     'thinking': text_value(slot.get('thinking')), 'explain': 'x-herdr'})
        current[f'slot.{number}'] = {'harness': harness, 'model': rows[-1]['model'], 'thinking': rows[-1]['thinking']}
    return rows, {'path': shown_path(path, home), 'state': state, 'current': current}


# The texts of a catalog item that the page shows.
TEXT_KEYS = ('title', 'description', 'when_on', 'when_off')


def edition_catalog(catalog):
    """The catalog without the items of the harnesses that this edition of the kit leaves out (edition.absent_items),
    and without the sentences of the other items about them (edition.text): the page of the core edition shows no row,
    no explanation and no sentence of Claude Code or agy."""
    absent = edition.absent_items()
    return {**catalog, 'items': [{**item, **{key: edition.text(item[key]) for key in TEXT_KEYS if key in item}}
                                 for item in catalog.get('items', []) if item.get('name') not in absent]}


def read_guide(kit):
    """The text of the module guide of the kit, or '' when it cannot be read."""
    try:
        return (Path(kit) / 'docs' / 'guides' / 'modules.md').read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return ''


def explanation_list(config, home=None):
    """The explanations of the page (`explanations`) with no other read: the catalog and the module guide of the kit.
    The explanation read of the app page uses it; it runs no inventory."""
    kit = places(config, home)['kit']
    catalog, _ = read_json(kit / 'config' / 'catalog.json')
    return explanations(edition_catalog(catalog or {}), read_guide(kit))


def gather(config, inventory, home=None):
    """The data of the page as a JSON-ready object. `inventory` is an Inventory. With an explicit `home`, each file of
    the page is under that home: XDG_CONFIG_HOME applies only without it."""
    xdg = os.environ.get('XDG_CONFIG_HOME') if home is None else None
    where = places(config, home)
    kit, home = where['kit'], where['home']
    catalog, catalog_state = read_json(kit / 'config' / 'catalog.json')
    manifest, _ = read_json(kit / 'config' / 'manifest.json')
    catalog, manifest = edition_catalog(catalog or {}), manifest or {}
    guide = read_guide(kit)
    reading = inventory.read(kit, where['profile'])
    groups = []
    for group in catalog.get('groups', []):
        rows = []
        for item in (item for item in catalog.get('items', []) if item.get('group') == group.get('id')):
            live = reading['items'].get(item['name'])
            state, kind = item_state(live)
            rows.append({'name': item['name'], 'title': item.get('title') or item['name'], 'state': state,
                         'kind': kind, 'installed': text_value((live or {}).get('version_installed')),
                         'pinned': text_value((live or {}).get('version_pinned')), 'explain': 'x-' + item['name']})
        groups.append({'id': group.get('id'), 'title': group.get('title') or group.get('id'), 'items': rows})
    files = settings_files(where)
    blocks = [settings_block(harness, files[harness], home) for harness in edition.harnesses()]
    for block in blocks:
        for row in block['keys']:
            row['explain'] = settings_explain(block['harness'], row['key'])
    pi_settings, _ = read_json(files['pi'])
    pi_allowed = {key: (pi_settings or {}).get(key) for key in ('packages', 'skills')}
    models, models_source = model_rows(blocks, home, xdg)
    return {'host': socket.gethostname(), 'time': reading['time'], 'note': where['note'],
            'catalog': catalog_state, 'inventoryError': reading['error'], 'groups': groups, 'settings': blocks,
            'skills': skills(kit, home, where['profile'], pi_allowed, catalog, manifest),
            'models': models, 'modelsFile': models_source, 'explanations': explanations(catalog, guide)}


# ---------------------------------------------------------------------------
# The JSON of the app page: GET /api/v1/configuratr/inventory (packages/servr/api/openapi.json)
# ---------------------------------------------------------------------------
MODULE_FIELDS = ('name', 'title', 'state', 'kind', 'installed', 'pinned', 'explain')
SKILL_FIELDS = ('name', 'description', 'path', 'explain')
MODEL_FIELDS = ('source', 'role', 'harness', 'model', 'thinking', 'explain')
EXPLANATION_FIELDS = ('id', 'name', 'title', 'description', 'when_on', 'when_off', 'needs', 'docs', 'guide')


def controls(harness):
    """The rows of the edit table of the settings file of `harness`, in the order of ALLOWED: {key, explain, kind} and
    the choices of a `choice` key or the bounds of an `int` key. A key outside EDIT has the kind `read-only`."""
    out = []
    for key in ALLOWED[harness]:
        spec = EDIT[harness].get(key)
        row = {'key': key, 'explain': settings_explain(harness, key), 'kind': spec[0] if spec else 'read-only'}
        if spec and spec[0] == 'choice':
            row['choices'] = list(spec[1])
        if spec and spec[0] == 'int':
            row['low'], row['high'] = spec[1], spec[2]
        out.append(row)
    return out


def herdr_entries(current):
    """The `current` object of model_rows ({"<role>.<harness>" or "slot.<n>": {...}}) as a list: an object with free
    keys has no schema in openapi.json."""
    return [{'entry': entry, 'harness': values.get('harness'), 'model': values.get('model'),
             'thinking': values.get('thinking')} for entry, values in current.items()]


def inventory(data, edit, hosts=()):
    """The answer of the inventory read of the app page: the data of the page (`gather`, scrubbed there) with no
    explanation text, and the other hosts of the band (`hosts`, configuratr_snapshot.hosts_data). Each field is named
    here, so a later field of `gather` stays out of the answer until it is added here. `harnesses` lists the harnesses
    of the edition, in the order of the columns of the app page, with their facts (HARNESS_FACTS). With `edit` (the
    local address only, as `render`) also the facts of the edit controls: the rows of each settings file, the Herdr
    choices and entries, the lock notes, hints and version token of the skills table, and the snapshot button.
    Without `edit` the answer holds none of them: the public page draws no edit control."""
    edit = bool(edit)
    kept = edition.harnesses()
    skill_columns = skill_harnesses()
    settings = []
    for block in data['settings']:
        out = {name: block[name] for name in ('harness', 'label', 'path', 'state')}
        out['keys'] = [{'key': row['key'], 'value': row['value'], 'explain': row['explain']} for row in block['keys']]
        if 'compactModels' in block:
            out['compactModels'] = block['compactModels']
        if edit:
            out['controls'] = controls(block['harness'])
        settings.append(out)
    skills_edit = edit and bool(data.get('skillsVersion'))
    skills_out = []
    for skill in data['skills']:
        out = {name: skill[name] for name in SKILL_FIELDS}
        out['links'] = {harness: bool(skill['links'].get(harness)) for harness in skill_columns}
        if skills_edit:
            locks = skill.get('locks') or {}
            out['locks'] = {harness: locks[harness] for harness in skill_columns if harness in locks}
            out['hints'] = {harness: hint for harness, hint in (skill.get('hints') or {}).items()
                            if harness in skill_columns}
        skills_out.append(out)
    source = data['modelsFile']
    answer = {
        'edit': edit, 'host': data['host'], 'time': data['time'], 'note': data['note'], 'catalog': data['catalog'],
        'inventoryError': data['inventoryError'], 'hosts': list(hosts),
        'harnessLabels': {harness: HARNESS_LABELS[harness] for harness in kept},
        'harnesses': [{'id': harness, 'short': HARNESS_FACTS[harness]['short'],
                       'levels': list(HARNESS_FACTS[harness]['levels']), 'lowest': HARNESS_FACTS[harness]['lowest']}
                      for harness in kept],
        'groups': [{'id': group['id'], 'title': group['title'],
                    'items': [{name: item[name] for name in MODULE_FIELDS} for item in group['items']]}
                   for group in data['groups']],
        'settings': settings, 'skills': skills_out,
        'models': [{name: row[name] for name in MODEL_FIELDS} for row in data['models']],
        'modelsFile': {'path': source['path'], 'state': source['state']},
        'explanations': [{'id': item['id'], 'name': item['name'], 'title': item['title']}
                         for item in data['explanations']],
    }
    if edit:
        answer['modelsFile']['current'] = herdr_entries(source.get('current') or {})
        answer['choices'] = {'levels': list(LEVELS), 'herdrRoles': list(HERDR_ROLES),
                             'herdrHarnesses': list(kept), 'herdrSlots': list(HERDR_SLOTS)}
        if skills_edit:
            answer['skillsVersion'] = data['skillsVersion']
            answer['skillsOff'] = data.get('skillsOff') or None
        if data.get('snapshotButton'):
            answer['snapshotButton'] = dict(data['snapshotButton'])
    return answer


def explanation(item):
    """The answer of the explanation read of the app page: one item of `explanations`, with its guide text as
    Markdown."""
    return {name: item[name] for name in EXPLANATION_FIELDS}


# ---------------------------------------------------------------------------
# The HTML of the page
# ---------------------------------------------------------------------------
def e(value):
    return html.escape('' if value is None else str(value))


def value_html(value):
    if isinstance(value, (dict, list)):
        return f'<pre class="cfg-value">{e(json.dumps(value, indent=2, ensure_ascii=False))}</pre>'
    if value is None:
        return '<span class="cfg-none">not set</span>'
    return f'<code>{e(json.dumps(value, ensure_ascii=False))}</code>'


def table(head, rows):
    return ('<div class="cfg-scroll"><table class="cfg-table"><thead><tr>'
            + ''.join(f'<th scope="col">{e(cell)}</th>' for cell in head) + '</tr></thead><tbody>'
            + ''.join(rows) + '</tbody></table></div>')


def mark(on):
    return '<td class="cfg-mark cfg-yes">yes</td>' if on else '<td class="cfg-mark cfg-no">no</td>'


def modules_html(data):
    parts = []
    if data['inventoryError']:
        parts.append(f'<p class="cfg-alert" role="status">{e(data["inventoryError"])}</p>')
    if data['catalog'] != 'ok':
        parts.append(f'<p class="cfg-alert">The catalog config/catalog.json is {e(data["catalog"])}.</p>')
    for group in data['groups']:
        rows = [f'<tr><td><a href="#{e(item["explain"])}">{e(item["title"])}</a> <code>{e(item["name"])}</code></td>'
                f'<td><span class="cfg-state cfg-{e(item["kind"])}">{e(item["state"])}</span></td>'
                f'<td>{e(item["installed"] or "")}</td><td>{e(item["pinned"] or "")}</td></tr>'
                for item in group['items']]
        parts.append(f'<section class="cfg-group" id="group-{e(group["id"])}"><h3>{e(group["title"])}</h3>'
                     + table(('Item', 'State', 'Installed', 'Pinned'), rows) + '</section>')
    return ''.join(parts)


def options_html(values, chosen, labels=None):
    return ''.join(f'<option value="{e(value)}"{" selected" if value == chosen else ""}>'
                   f'{e((labels or {}).get(value, value))}</option>' for value in values)


def control_html(harness, key, value):
    """The edit control of one key of EDIT: a form that configuratr.js sends to the preview, then to the save."""
    spec = EDIT[harness][key]
    kind, ident = spec[0], f'cfg-{harness}-{key}'
    label = f'<label class="cfg-sr" for="{ident}">New value of {e(key)}</label>'
    if kind == 'bool':
        field = (f'<select id="{ident}" name="value">'
                 + options_html(('true', 'false'), json.dumps(value) if isinstance(value, bool) else None) + '</select>')
    elif kind == 'choice':
        values = spec[1] + ((value,) if isinstance(value, str) and value not in spec[1] else ())
        field = f'<select id="{ident}" name="value">' + options_html(values, value) + '</select>'
    elif kind == 'int':
        shown = value if type(value) is int else ''
        field = (f'<input id="{ident}" name="value" type="number" min="{spec[1]}" max="{spec[2]}" step="1" '
                 f'value="{e(shown)}" inputmode="numeric">')
    elif kind == 'text':
        field = (f'<input id="{ident}" name="value" type="text" maxlength="200" autocomplete="off" spellcheck="false" '
                 f'value="{e(value if isinstance(value, str) else "")}">')
    elif kind == 'list':
        lines = '\n'.join(item for item in value if isinstance(item, str)) if isinstance(value, list) else ''
        label = f'<label class="cfg-sr" for="{ident}">New value of {e(key)}, one item on each line</label>'
        field = f'<textarea id="{ident}" name="value" rows="4" spellcheck="false">{e(lines)}</textarea>'
    else:  # levels: one entry of a {model: level} object
        names = sorted(name for name in value) if isinstance(value, dict) else []
        label = (f'<label class="cfg-sr" for="{ident}">Model name of the entry</label>'
                 f'<label class="cfg-sr" for="{ident}-level">Thinking level of the entry</label>')
        field = (f'<input id="{ident}" name="entry" type="text" maxlength="200" autocomplete="off" spellcheck="false" '
                 f'placeholder="model name" list="{ident}-names">'
                 f'<datalist id="{ident}-names">' + ''.join(f'<option value="{e(name)}">' for name in names)
                 + f'</datalist><select id="{ident}-level" name="value">'
                 + options_html(('',) + LEVELS, None, {'': 'remove the entry'}) + '</select>')
    return (f'<form class="cfg-edit" data-file="{harness}" data-key="{e(key)}" data-kind="{kind}">{label}{field}'
            '<button type="submit">Review</button></form>')


def settings_html(data, edit=False):
    parts = []
    for block in data['settings']:
        head = (f'<article class="cfg-card"><h3>{e(block["label"])}</h3>'
                f'<p class="cfg-path"><code>{e(block["path"])}</code></p>')
        if block['state'] != 'ok':
            parts.append(head + f'<p class="cfg-none">The file is {e(block["state"])}.</p></article>')
            continue
        harness, values = block['harness'], {row['key']: row for row in block['keys']}
        rows = []
        for key in ALLOWED[harness]:
            row = values.get(key)
            if row is None and not (edit and key in EDIT[harness]):
                continue
            explain = row['explain'] if row else settings_explain(harness, key)
            change = ''
            if edit:
                change = ('<td>' + (control_html(harness, key, row['value'] if row else None) if key in EDIT[harness]
                                    else '<span class="cfg-none">read-only</span>') + '</td>')
            rows.append(f'<tr><th scope="row"><a href="#{e(explain)}">{e(key)}</a></th>'
                        f'<td>{value_html(row["value"] if row else None)}</td>{change}</tr>')
        head_cells = ('Key', 'Value', 'Change') if edit else ('Key', 'Value')
        body = table(head_cells, rows) if rows else '<p class="cfg-none">No key of the list is set.</p>'
        if block.get('compactModels'):
            body += (f'<p class="cfg-note">For a model with its own <code>modelSettings.&lt;model&gt;.autoCompactWindow'
                     f'</code>, that value wins over <code>autoCompactWindow</code>. Models with their own value in this '
                     f'file: {block["compactModels"]}.</p>')
        parts.append(head + body + '</article>')
    if edit:
        claude = 'claude' in edition.harnesses()
        note = ('<p class="cfg-note cfg-edit-note">A harness reads its settings at start, so a new session gets the '
                'change. '
                + ('Claude Code also applies most keys to a running session; it reads <code>model</code> and '
                   '<code>modelSettings</code> only at start. ' if claude else '')
                + 'Review shows the changed entry; on Save, Servr keeps a '
                'backup copy beside the file (<code>&lt;name&gt;.bak-&lt;time&gt;</code>) and then replaces the file '
                'in one step. <code>packages</code>, <code>extensions</code>, <code>skills</code>'
                + (' and <code>enabledPlugins</code>' if claude else '')
                + ' load code at the next start, so they stay read-only here; the boxes of '
                'the Skills section write single entries of <code>skills</code>.</p>')
    else:
        note = '<p class="cfg-note">Edits work only on the local address of Servr.</p>'
    return note + f'<div class="cfg-cards{" cfg-editing" if edit else ""}">' + ''.join(parts) + '</div>'


def switch_html(skill, harness):
    """The box of one harness cell of the skills table (the local address): checked when the mark is on; disabled,
    with the note of `skill['locks']` as its title and a visible marker, when Save cannot change it."""
    on = ' checked' if skill['links'][harness] else ''
    label = f'{skill["name"]} for {HARNESS_LABELS[harness]}'
    note = (skill.get('locks') or {}).get(harness, 'No state of this cell.')
    if note:
        return (f'<td class="cfg-mark cfg-locked" title="{e(note)}"><input type="checkbox" class="cfg-switch" '
                f'data-harness="{harness}" aria-label="{e(label)}, locked: {e(note)}" disabled{on}>'
                '<span class="cfg-lock" aria-hidden="true">locked</span></td>')
    # A hint of configuratr_skills (another kit skill has the same link name) goes in the title and the label.
    hint = (skill.get('hints') or {}).get(harness)
    title, label = (f' title="{e(hint)}"', f'{label}: {hint}') if hint else ('', label)
    return (f'<td class="cfg-mark"{title}><input type="checkbox" class="cfg-switch" data-harness="{harness}" '
            f'aria-label="{e(label)}"{on}></td>')


# The skill places of each harness, for the note of the skills table.
SKILL_PLACES = {'claude': '<code>~/.claude/skills</code> for Claude Code',
                'pi': ('<code>~/.agents/skills</code>, the profile, its <code>skills</code> list and its local package '
                       'entries for Pi'),
                'agy': '<code>~/.gemini/config/skills</code> for agy'}


def skills_html(data, edit=False):
    """The skills table, with a column for each harness of the edition. With `edit` and the version token of
    configuratr_skills.annotate, each harness cell is a box and each harness head has a select-all box; the table is a
    form that configuratr.js sends to the review."""
    edit = edit and bool(data.get('skillsVersion'))
    columns = skill_harnesses()
    links = [harness for harness in columns if harness != 'pi']
    rows = [f'<tr data-skill="{e(skill["path"])}"><td class="cfg-skill"><a href="#{e(skill["explain"])}">'
            f'{e(skill["name"])}</a><span class="cfg-sub">{e(skill["path"])}</span></td>'
            f'<td class="cfg-desc">{e(skill["description"])}</td>'
            + ''.join(switch_html(skill, harness) if edit else mark(skill['links'][harness])
                      for harness in columns) + '</tr>'
            for skill in data['skills']]
    heads = ''.join(
        f'<th scope="col" class="cfg-mark"><span>{e(HARNESS_LABELS[harness])}</span>'
        + (f'<input type="checkbox" class="cfg-all" data-harness="{harness}" '
           f'aria-label="Select all for {e(HARNESS_LABELS[harness])}">' if edit else '') + '</th>'
        for harness in columns)
    body = ('<div class="cfg-scroll"><table class="cfg-table cfg-skills-table"><thead><tr>'
            '<th scope="col" class="cfg-skill">Skill</th><th scope="col" class="cfg-desc">Description</th>'
            + heads + '</tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')
    note = ('<p class="cfg-note">A mark says that a skill place of the harness holds this skill folder of the kit: a '
            'link to it, or the copy of a Walkr skill that the Walkr setup wrote. The places: '
            + '; '.join(SKILL_PLACES[harness] for harness in SKILL_ORDER if harness in columns) + '.</p>')
    if not edit:
        return note + body
    # The installers that read the off record: install.sh, and the agy installer in an edition with agy.
    readers = ('<code>install.sh</code> and <code>scripts/kit_agy.py</code> link' if 'agy' in links
               else '<code>install.sh</code> links')
    note += ('<p class="cfg-note cfg-edit-note">Review lists each changed box with its link or settings entry; nothing '
             'changes before Save. '
             + (f'For {" and ".join(HARNESS_LABELS[harness] for harness in links)}, Save removes or adds only a link '
                'into the kit, and keeps the off choice in the off record '
                f'<code>~/.local/share/tenant-pi/skills-off.json</code>: {readers} no skill that it names, and on '
                'takes the name out. ' if links else '')
             + 'For Pi, Save writes a <code>-</code> or <code>+</code> entry in the <code>skills</code> '
             'list of the profile settings, with a backup copy; an install keeps these entries. A locked box says why '
             'it cannot change here. A new session of the harness gets the change.</p>')
    if data.get('skillsOff'):
        note += f'<p class="cfg-note cfg-off-note">{e(data["skillsOff"])}</p>'
    return (note + f'<form class="cfg-skills" data-version="{e(data["skillsVersion"])}">' + body
            + '<div class="cfg-skill-actions"><button type="submit">Review</button></div></form>')


def herdr_html(source):
    """The two edit forms of the Herdr role table: a cell of a role and a harness, and a reviewer slot."""
    current = e(json.dumps(source.get('current') or {}, ensure_ascii=False))
    levels = options_html(('',) + LEVELS, None, {'': 'not set'})
    harnesses = options_html(edition.harnesses(), None, HARNESS_LABELS)
    action = '<select name="action" id="{0}-action">' + options_html(('set', 'remove'), 'set', {
        'set': 'Set', 'remove': 'Remove'}) + '</select>'

    def form(kind, title, first):
        ident = f'cfg-herdr-{kind}'
        return (f'<form class="cfg-edit cfg-herdr" data-file="herdr" data-key="roles" data-kind="{kind}" '
                f'data-current="{current}"><h3>{title}</h3><div class="cfg-fields">{first}'
                f'<label>Harness <select name="harness" id="{ident}-harness">{harnesses}</select></label>'
                f'<label>Model <input name="model" id="{ident}-model" type="text" maxlength="200" autocomplete="off" '
                f'spellcheck="false"></label>'
                f'<label>Thinking <select name="thinking" id="{ident}-thinking">{levels}</select></label>'
                f'<label>Action {action.format(ident)}</label></div><button type="submit">Review</button></form>')

    roles = '<label>Role <select name="role" id="cfg-herdr-cell-role">' + options_html(HERDR_ROLES, None) + \
        '</select></label>'
    slots = '<label>Slot <select name="slot" id="cfg-herdr-slot-number">' + options_html(HERDR_SLOTS, None) + \
        '</select></label>'
    return ('<div class="cfg-edits">' + form('cell', 'Change a role cell', roles)
            + form('slot', 'Change a reviewer slot', slots) + '</div>'
            '<p class="cfg-note">Slot 1 wins over the reviewer cell of the same harness'
            + (' (and Claude account)' if 'claude' in edition.harnesses() else '')
            + '; slots 2 to 4 are extra reviewer inputs. A new Herdr pane reads the table at its start.</p>')


def models_html(data, edit=False):
    rows = [f'<tr><td>{e(row["source"])}</td><td>{e(row["role"])}</td>'
            f'<td><a href="#{e(row["explain"])}">{e(row["harness"])}</a></td>'
            f'<td>{value_html(row["model"]) if row["model"] is None else "<code>" + e(row["model"]) + "</code>"}</td>'
            f'<td>{e(row["thinking"] or "")}</td></tr>' for row in data['models']]
    source = data['modelsFile']
    note = (f'<p class="cfg-note">The Herdr roles come from <code>{e(source["path"])}</code>'
            + ('' if source['state'] == 'ok' else f': the file is {e(source["state"])}') + '.</p>')
    edits = herdr_html(source) if edit and source['state'] == 'ok' else ''
    return note + table(('Source', 'Role', 'Harness', 'Model', 'Thinking'), rows) + edits


REVIEW_HTML = ('<dialog id="cfg-review" class="cfg-review" aria-labelledby="cfg-review-title">'
               '<h2 id="cfg-review-title">Review the change</h2><p class="cfg-path"><code id="cfg-review-path"></code></p>'
               '<pre id="cfg-review-diff" class="cfg-diff"></pre><p id="cfg-review-note" role="status"></p>'
               '<div class="cfg-review-actions"><button type="button" id="cfg-confirm">Save</button>'
               '<button type="button" id="cfg-cancel">Close</button></div></dialog>')


def explanations_html(data):
    parts = []
    for item in data['explanations']:
        facts = ''.join(f'<dt>{label}</dt><dd>{e(item[key])}</dd>'
                        for key, label in (('when_on', 'When on'), ('when_off', 'When off'), ('needs', 'Needs'))
                        if item[key])
        docs = f'<p class="cfg-sub">Document: <code>{e(item["docs"])}</code></p>' if item['docs'] else ''
        guide = (f'<details class="cfg-guide"><summary>From the module guide</summary>'
                 f'<pre class="md-source">{e(item["guide"])}</pre></details>' if item['guide'] else
                 '<p class="cfg-none">The module guide has no section for this item.</p>')
        parts.append(f'<section class="cfg-explain" id="{e(item["id"])}"><h3>{e(item["title"])} '
                     f'<code>{e(item["name"])}</code></h3><p>{e(item["description"])}</p>'
                     + (f'<dl>{facts}</dl>' if facts else '') + docs + guide + '</section>')
    return ''.join(parts)


def snapshot_html(facts):
    """The snapshot button of the local page (configuratr_snapshot.py): the time of the last good snapshot of this
    host, and the slug that a new snapshot replaces."""
    last = facts['last'].replace('T', ' ').replace('Z', ' UTC') if facts['last'] else None
    state = f'Last snapshot {e(last)}.' if last else 'No snapshot yet.'
    if facts['error']:
        state += f' The last upload failed: {e(facts["error"])}'
    target = (f'It replaces the artifact <code>{e(facts["slug"])}</code>; each save of this page makes one too.'
              if facts['slug'] else 'No snapshot slug is set: the button makes a new artifact, and a save makes none.')
    return ('<div class="cfg-snapshot"><button type="button" id="cfg-snapshot">Save snapshot</button>'
            f'<p class="cfg-note" id="cfg-snapshot-note" role="status">{state} {target}</p></div>')


def render(data, edit=False):
    """The main element of the page (HTML). With `edit` (the local address only), the edit controls, the snapshot
    button (when `data` holds `snapshotButton`) and the review dialog."""
    toc = ('<nav class="cfg-toc" aria-label="Page sections">'
           + ''.join(f'<a href="#{key}">{label}</a>' for key, label in SECTIONS) + '</nav>')
    note = f'<p class="cfg-alert">{e(data["note"])}</p>' if data['note'] else ''
    if edit and data.get('snapshotButton'):
        note += snapshot_html(data['snapshotButton'])
    bodies = {'modules': modules_html, 'settings': lambda data: settings_html(data, edit),
              'skills': lambda data: skills_html(data, edit),
              'models': lambda data: models_html(data, edit), 'explanations': explanations_html}
    return ('<main class="cfg" id="main" tabindex="-1">' + toc + note
            + ''.join(f'<section class="cfg-section" id="{key}"><h2>{label}</h2>{bodies[key](data)}</section>'
                      for key, label in SECTIONS)
            + (REVIEW_HTML if edit else '') + '</main>')

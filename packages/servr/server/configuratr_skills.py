"""The skill switches of the Configuratr page: turn a kit skill on or off for one harness, on the local address.

A request names each row by the kit folder path of a skill as the page lists it (configuratr_page.skills), a harness
(`claude`, `pi` or `agy`, as far as this edition of the kit has it: configuratr_page.skill_harnesses) and the new
state. The server takes each place, the kit folder and the link target from its
own data (configuratr_page.places and skills), never from the request, and refuses a value that is not on the list.

- Claude Code (~/.claude/skills) and agy (~/.gemini/config/skills): Save removes an entry only when it is a link whose
  real path is the kit skill folder, and adds the link <place>/<folder name> -> <kit skill folder> (the name and the
  target form of install.sh and the agy installer of the full edition) only when that name is free.
- Pi: one write of the profile settings file with the parts of configuratr_write (the lock folder of Pi, a backup
  copy, a temporary file and a rename). Off drops a plain or `+` entry of the skill, then adds a `-` entry for each
  place that still loads it; on drops each `!` and `-` entry that names the skill, then adds a `+` entry (after a `!`
  glob) or the kit folder as a plain entry when no place finds it. An entry for <profile>/skills or ~/.agents/skills
  is the path of the SKILL.md relative to its base, as `pi config` writes it, or the absolute path when the other base
  holds the same relative path; for a plain entry it is the absolute path.
- Locked (no change on Save, a note says why): a Walkr skill (the Walkr setup writes its copies), a place entry that
  is no link into the kit (a real folder, a Walkr copy), a link name that another entry holds, a missing place
  folder, a Pi row that a local package entry loads, or puts in the map of Pi as off before the `skills` list when
  no entry of <profile>/skills or ~/.agents/skills finds it (`packages` is read-only here), each Pi row when the
  settings file cannot be written back unchanged, and a Pi row that no entry of the `skills` list turns over.
- Two kit skills with the same folder name share one link name: their free cells of Claude Code and agy get a hint,
  and a request that turns on both for one harness is refused.
- The off record ~/.local/share/tenant-pi/skills-off.json, {"version": 1, "claude": [names], "agy": [names]}, names
  the skills that Save turned off for Claude Code and agy (a name is the link name, the folder name of the kit
  skill). install.sh and the agy installer of the full edition link no skill that it names (scripts/kit_skills_off.py reads it there).
  Save writes it before the links, in the same step: off adds the name for that harness, on takes it out. When a link
  step fails, Save writes the record again with only the changes of the done link steps, or puts the old bytes back.
  A missing record names no skill. A record that is a link, that has a link or a non-folder in its folders below the
  home folder, that cannot be read or that has another shape names no skill either; the page says so, and a Save of
  a Claude Code or agy row is refused until the owner fixes or moves it.

The version token is an HMAC of the Pi settings bytes, of the entries (name, kind, link text) of the four skill
places and of the bytes of the off record, with the random key of configuratr_write. The page gets it with the
table; a preview or a Save after an outside change is refused. After Save the server reads the marks again with the
same functions and answers each row's new state. Python 3 standard library only.
"""
import contextlib
import copy
import fnmatch
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat

import configuratr_page as page
import configuratr_write as write

# The link places of the kit skills: the links of install.sh (Claude Code) and of the agy installer of the full edition (agy).
LINK_PLACES = {'claude': ('.claude', 'skills'), 'agy': ('.gemini', 'config', 'skills')}
# The off record of the skills that Save turned off for Claude Code and agy, below the home folder: the folder of the
# other host record of the kit (kit-aws-claude.json of scripts/kit_aws.py). This server reads it with its own code.
OFF_RECORD = ('.local', 'share', 'tenant-pi', 'skills-off.json')
OFF_VERSION = 1
# A select-all of each harness is about 100 bytes for each row.
BODY_LIMIT = 65536
CHANGE_KEYS = frozenset(('skill', 'harness', 'on'))


def word(on):
    return 'on' if on else 'off'


# ---------------------------------------------------------------------------
# The state: the rows, their lock notes and the version token
# ---------------------------------------------------------------------------
def listing(folder):
    """[[name, kind, link text]] of the entries of `folder`, for the version token."""
    out = []
    for entry in page.entries(folder):
        try:
            mode = os.lstat(entry).st_mode
            text = os.readlink(entry) if stat.S_ISLNK(mode) else ''
        except OSError:
            continue
        out.append([entry.name, 'link' if stat.S_ISLNK(mode) else 'folder' if stat.S_ISDIR(mode) else 'file', text])
    return out


def token(state, raw):
    places = (*state['places'].values(), state['profile'] / 'skills', state['home'] / '.agents' / 'skills')
    off = state['off']
    facts = json.dumps([[str(folder), listing(folder)] for folder in places]
                       + [[str(off['path']), off['raw'].hex() if off['raw'] is not None else None]]).encode()
    mac = hmac.new(write.VERSION_KEY, digestmod=hashlib.sha256)
    for part in (raw, facts):
        mac.update(len(part).to_bytes(8, 'big'))
        mac.update(part)
    return mac.hexdigest()


def read(config, home=None):
    """The state of the skills table: the rows of configuratr_page.skills, each with its real kit folder and a lock
    note for each harness (None when Save can turn the cell over), the facts of the plan and the version token."""
    where = page.places(config, home)
    kit, profile, home = Path(where['kit']), Path(where['profile']), Path(where['home'])
    path = page.settings_files(where)['pi']
    try:
        raw, data, newline, mode = write.load(path, 'pi')
        pi = {'path': path, 'raw': raw, 'data': data, 'newline': newline, 'mode': mode, 'error': None}
    except write.Refusal as refused:
        data, _ = page.read_json(path)
        pi = {'path': path, 'raw': None, 'data': data or {}, 'error': refused.message}
        try:
            raw = path.read_bytes()
        except OSError:
            raw = b''
    settings = {key: pi['data'].get(key) for key in ('packages', 'skills')}
    state = {'kit': kit, 'profile': profile, 'home': home, 'pi': pi, 'walkr': page.real(kit / 'packages' / 'walkr'),
             'view': page.pi_places(profile, home, settings),
             # An edition without the harness reads no place of it.
             'places': {harness: home.joinpath(*parts) for harness, parts in LINK_PLACES.items()
                        if harness in page.skill_harnesses()}}
    state['found'] = {harness: [(entry, page.real(entry)) for entry in page.entries(folder)]
                      for harness, folder in state['places'].items()}
    state['off'] = off_read(home)
    state['rows'] = page.skills(kit, home, profile, settings, {}, {})
    state['columns'] = page.skill_harnesses()
    for row in state['rows']:
        row['folder'] = page.real(kit / row['path']) or kit / row['path']
        row['locks'] = {harness: lock_note(state, row, harness) for harness in state['columns']}
    # Two kit skills with the same folder name add the same link: each free cell of them gets a hint (see plan).
    for harness in (one for one in LINK_PLACES if one in state['columns']):
        free = {}
        for row in state['rows']:
            if not row['locks'][harness] and not row['links'][harness]:
                free.setdefault(Path(row['path']).name, []).append(row)
        for name, twins in free.items():
            for row in twins if len(twins) > 1 else ():
                others = ', '.join(other['path'] for other in twins if other is not row)
                row.setdefault('hints', {})[harness] = (f'The kit skill {others} has the same link name {name}: '
                                                        'turn on one of them.')
    state['version'] = token(state, raw)
    return state


def annotate(data, config, home=None):
    """Add to the data of the page (configuratr_page.gather) the lock notes of the skills table and the version token:
    the local address draws a box for each harness cell. The marks come from the same reading as the token."""
    state = read(config, home)
    rows = {row['path']: row for row in state['rows']}
    for skill in data['skills']:
        found = rows.get(skill['path'])
        if found is None:
            skill['locks'] = {harness: 'The kit changed. Load the page again.' for harness in state['columns']}
            continue
        skill['links'], skill['locks'], skill['hints'] = found['links'], found['locks'], found.get('hints', {})
    data['skillsVersion'] = state['version']
    data['skillsOff'] = off_note(state)
    return data


def shown(state, path):
    return page.shown_path(path, state['home'])


def walkr_template(state, row):
    """True for a Walkr skill of the kit: its folder is a template, and the Walkr setup writes the copies."""
    walkr = state['walkr']
    return walkr is not None and row['folder'].parent == walkr / 'skills' and row['folder'].name in page.WALKR_SKILLS


def lock_note(state, row, harness):
    """Why Save cannot turn the cell of `row` and `harness` over, or None."""
    if walkr_template(state, row):
        return 'A Walkr skill: the Walkr setup writes its copies.'
    if harness == 'pi':
        return pi_note(state, row)
    return link_step(state, row, harness, not row['links'][harness])[0]


# ---------------------------------------------------------------------------
# Claude Code and agy: the links of the place
# ---------------------------------------------------------------------------
def link_step(state, row, harness, on):
    """(lock note, step) of turning the kit skill of `row` on or off in the link place of `harness`."""
    skill, place = row['folder'], state['places'][harness]
    if not on:
        holders = [entry for entry, target in state['found'][harness]
                   if page.is_kit_skill(target, skill, state['walkr'])]
        for entry in holders:
            if not entry.is_symlink():
                kind = 'A Walkr setup copy' if page.walkr_copy(entry, skill, state['walkr']) else 'A real folder'
                return f'{kind} holds it: {shown(state, entry)}.', None
            if page.real(entry) != skill:
                return f'A link to a Walkr setup copy holds it: {shown(state, entry)}.', None
        return None, {'kind': 'unlink', 'harness': harness, 'skill': skill, 'entries': holders}
    entry = place / (state['kit'] / row['path']).name
    if not place.is_dir():
        return f'The folder {shown(state, place)} does not exist.', None
    if os.path.lexists(entry):
        if entry.is_symlink():
            what = 'a link to another place' if entry.exists() else 'a broken link'
        else:
            what = 'a real folder' if entry.is_dir() else 'a file'
        return f'The name {entry.name} in {shown(state, place)} holds {what}.', None
    return None, {'kind': 'link', 'harness': harness, 'skill': skill, 'entry': entry}


# ---------------------------------------------------------------------------
# Pi: the entries of the skills list of the profile settings
# ---------------------------------------------------------------------------
def with_list(state, entries):
    """The view of configuratr_page.pi_places with the `skills` list `entries`."""
    profile, auto, _, packages, _ = state['view']
    plain, overrides = page.skills_part(entries, profile, state['home'])
    return (profile, auto, plain, packages, overrides)


def entry_form(state, base, folder, kind):
    """The path of a `+` or `-` entry for one place of Pi (see the module text)."""
    file = folder / 'SKILL.md'
    if kind == 'auto':
        rel = page.posix_relative(file, base)
        bases = (state['profile'], state['home'] / '.agents')
        if rel and not any(os.path.lexists(other / rel) for other in bases if other != base):
            return rel
    return str(file)


def pi_entries(state, entries, skill, on):
    """(new list, dropped entries, added entries): the `skills` list `entries` with the kit skill folder `skill`
    turned on or off at the top level (see the module text)."""
    walkr = state['walkr']

    def places(items):
        return page.pi_top_places(skill, with_list(state, items), walkr)

    def loads(items):
        return page.pi_top_loads(skill, with_list(state, items), walkr)

    found = places(entries)
    exact = set().union(*(page.pattern_values(folder / 'SKILL.md', base)[1] for base, folder, _ in found))

    def names(item, signs):
        return isinstance(item, str) and item[:1] in signs and item[1:].removeprefix('./') in exact

    if on:
        out = [item for item in entries if not names(item, '!-')]
        if not loads(out):
            forms = ['+' + entry_form(state, *place) for place in found] if found else [str(skill)]
            out += [item for item in dict.fromkeys(forms) if item not in out]
    else:
        out = [item for item in entries if item not in (str(skill), str(skill / 'SKILL.md')) and not names(item, '+')]
        if loads(out):
            forms = ['-' + entry_form(state, *place) for place in places(out)]
            out += [item for item in dict.fromkeys(forms) if item not in out]
    return out, [item for item in entries if item not in out], [item for item in out if item not in entries]


def package_hides(entry, root, folder):
    """True when the local package entry `entry` (package root `root`) puts the SKILL.md of the kit skill folder
    `folder`, which it finds, in the map of Pi: an entry with a `skills` list puts each file it finds; with
    `autoload: false` only a file that a pattern of the list matches (a `+` or `-` pattern by the exact path)."""
    if not isinstance(entry, dict) or not isinstance(entry.get('skills'), list):
        return False
    if entry.get('autoload') is not False:
        return True
    rel = page.posix_relative(folder, page.real(root) or root)
    globs, exact = page.pattern_values((root / rel if rel else folder) / 'SKILL.md', root)
    for pattern in (one for one in entry['skills'] if isinstance(one, str) and one):
        body = (pattern[1:] if pattern[0] in '!+-' else pattern).removeprefix('./')
        if body in exact if pattern[0] in '+-' else any(fnmatch.fnmatchcase(value, body) for value in globs):
            return True
    return False


def pi_note(state, row):
    pi = state['pi']
    if pi['error']:
        return f'The Pi settings file: {pi["error"]}'
    entries = pi['data'].get('skills')
    if entries is not None and not isinstance(entries, list):
        return 'skills of the Pi settings is not a list.'
    folder = row['folder']
    if page.pi_package_loads(folder, state['view']):
        return 'A package entry loads it; packages is read-only here.'
    # Pi puts the files of the package entries in its map before the skills list and keeps the first entry of a path,
    # so a skills entry for that path does nothing. An entry of <profile>/skills or ~/.agents/skills has its own path
    # and wins over the package: there the skills list turns the row over.
    if (not any(kind == 'auto' for _, _, kind in page.pi_top_places(folder, state['view'], state['walkr']))
            and any(package_hides(entry, root, folder) for entry, root, roots in state['view'][3]
                    if any(page.discovered(one, folder) for one in roots))):
        if row['links']['pi']:
            # Only a plain entry of the skills list marks such a row on; Pi keeps the package file instead.
            return ('Pi does not load it: a package entry finds it first and leaves it off, so the plain entry of '
                    'the skills list does nothing; packages is read-only here.')
        return 'A package entry finds it and leaves it off; packages is read-only here.'
    on = not row['links']['pi']
    new = pi_entries(state, list(entries or []), row['folder'], on)[0]
    if page.pi_top_loads(row['folder'], with_list(state, new), state['walkr']) != on:
        return f'No entry of the skills list turns it {word(on)}.'
    return None


def pi_now(state, row, view):
    return page.pi_top_loads(row['folder'], view, state['walkr']) or page.pi_package_loads(row['folder'], view)


# ---------------------------------------------------------------------------
# The off record of Claude Code and agy
# ---------------------------------------------------------------------------
def off_names(data):
    """{harness: set of names} of a record object, or None for another shape (as scripts/kit_skills_off.py)."""
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != OFF_VERSION:
        return None
    names = {harness: data.get(harness, []) for harness in LINK_PLACES}
    for value in names.values():
        if not isinstance(value, list) or not all(isinstance(name, str) and name not in ('', '.', '..')
                                                  and '/' not in name and '\0' not in name for name in value):
            return None
    return {harness: set(value) for harness, value in names.items()}


def off_folders(home, path, create=False):
    """Why the folders of the off record `path` below `home` cannot hold it, or None. A folder that is a link or no
    folder refuses it (as safe_dir() of the agy installer of the full edition), so no write goes through a link to another place. With
    `create`, each missing folder is made; without, the walk stops at the first missing one."""
    home = Path(home)
    current = home
    for part in path.relative_to(home).parts[:-1]:
        current = current / part
        if create:
            with contextlib.suppress(FileExistsError):
                current.mkdir(mode=0o700 if current == path.parent else 0o777)
        if current.is_symlink():
            return f'the folder {page.shown_path(current, home)} is a link'
        if not current.is_dir():
            if not os.path.lexists(current):
                return None
            return f'{page.shown_path(current, home)} is not a folder'
    return None


def off_read(home):
    """{'path', 'raw' (the bytes, None when absent), 'names': {harness: set}, 'error' (why the record names no skill,
    or None)} of the off record."""
    path = Path(home).joinpath(*OFF_RECORD)
    found = {'path': path, 'raw': None, 'names': {harness: set() for harness in LINK_PLACES}, 'error': None}
    try:
        found['error'] = off_folders(home, path) or ('it is a link' if path.is_symlink() else None)
    except OSError as error:
        found['error'] = f'it cannot be read ({error.strerror or type(error).__name__})'
    if found['error']:
        return found
    try:
        found['raw'] = path.read_bytes()
    except FileNotFoundError:
        return found
    except OSError as error:
        found['error'] = f'it cannot be read ({error.strerror or type(error).__name__})'
        return found
    try:
        names = off_names(json.loads(found['raw'].decode('utf-8')))
    except (UnicodeDecodeError, ValueError, RecursionError):
        names = None
    if names is None:
        found['error'] = f'it is not a record of version {OFF_VERSION} with the lists claude and agy of skill names'
    else:
        found['names'] = names
    return found


def off_note(state):
    """The line of the page about the off record, or None in an edition with no harness of the record."""
    off = state['off']
    where = shown(state, off['path'])
    harnesses = [harness for harness in LINK_PLACES if harness in state['columns']]
    if not harnesses:
        return None
    if off['error']:
        return (f'The off record {where} cannot be used: {off["error"]}. No skill counts as turned off for an install, '
                f'and a Save of a {" or ".join(page.HARNESS_LABELS[harness] for harness in harnesses)} box is refused '
                'until you fix or move the file.')
    if off['raw'] is None:
        return f'The off record {where} does not exist: no skill is turned off for an install.'
    parts = [f'{page.HARNESS_LABELS[harness]}: {", ".join(sorted(off["names"][harness]))}'
             for harness in harnesses if off['names'][harness]]
    return f'The off record {where} names ' + ('; '.join(parts) if parts else 'no skill') + '.'


def off_step(state, steps):
    """The write of the off record for the link steps, or None when it stays as it is. Off adds the link name for the
    harness, on takes it out. A record that cannot be used refuses the plan."""
    if not steps:
        return None
    off = state['off']
    where = shown(state, off['path'])
    if off['error']:
        raise write.conflict(f'The off record {where} cannot be used: {off["error"]}. Nothing changed; fix or move the '
                             'file.')
    names = {harness: set(value) for harness, value in off['names'].items()}
    lines = []
    for step in steps:
        name, harness, label = step['name'], step['harness'], step['labels'][0]
        if step['kind'] == 'unlink' and name not in names[harness]:
            names[harness].add(name)
            lines.append(['-', f'{label}: add {name} to the off record {where}'])
        elif step['kind'] == 'link' and name in names[harness]:
            names[harness].discard(name)
            lines.append(['+', f'{label}: take {name} out of the off record {where}'])
    if not lines:
        return None
    return {'kind': 'record', 'names': names, 'labels': [], 'lines': lines, 'place': off['path']}


# ---------------------------------------------------------------------------
# The request and the plan
# ---------------------------------------------------------------------------
def check_shape(body):
    """(changes, version) of a request body, by form only: the list check needs the state."""
    if not isinstance(body, dict):
        raise write.bad('The body must be a JSON object.')
    if set(body) - {'changes', 'version'}:
        raise write.bad('The body may hold only changes and version.')
    version = body.get('version')
    if type(version) is not str or not re.fullmatch(r'[0-9a-f]{64}', version):
        raise write.bad('The request needs the version of the page.')
    changes = body.get('changes')
    if type(changes) is not list or not changes:
        raise write.bad('changes must be a list of rows.')
    columns = page.skill_harnesses()
    names = ', '.join(columns[:-1]) + ' or ' + columns[-1] if len(columns) > 1 else columns[0]
    for item in changes:
        harness = item.get('harness') if type(item) is dict else None
        if isinstance(harness, str) and harness in page.HARNESS_LABELS and harness not in columns:
            raise write.bad(page.not_in_edition(harness))
        if (type(item) is not dict or set(item) != CHANGE_KEYS or type(item['skill']) is not str
                or harness not in columns or type(item['on']) is not bool):
            raise write.bad(f'Each change holds skill (a kit folder of the list), harness ({names}) and on '
                            '(true or false).')
    if len({(item['skill'], item['harness']) for item in changes}) != len(changes):
        raise write.bad('A change names a row twice.')
    return changes, version


def resolve(state, changes):
    """[(row, harness, on)] of the changes: each skill must be a kit folder path of the list of the page."""
    rows = {row['path']: row for row in state['rows']}
    for item in changes:
        if item['skill'] not in rows:
            raise write.bad('A change names a skill that is not in the kit list of the page.')
    return [(rows[item['skill']], item['harness'], item['on']) for item in changes]


def label(row, harness, on):
    return f'{row["name"]} ({row["path"]}), {page.HARNESS_LABELS[harness]}, {word(on)}'


def plan(state, rows, version):
    """The steps of the changes: one Pi step for each Pi row, the write of the off record, then one link step for each
    row of Claude Code and agy. Each step has its labels and the lines of the review. A changed place, a locked row, a
    row that is already in the state or an off record that cannot be used is refused."""
    if not hmac.compare_digest(state['version'], version):
        raise write.conflict('The skills or their places changed after the page loaded. Nothing changed; load the '
                             'page again.')
    steps, pi_rows, links = [], [], {}
    for row, harness, on in rows:
        name = label(row, harness, on)
        if row['links'][harness] == on:
            raise write.bad(f'{name}: the row is already {word(on)}.')
        if row['locks'][harness]:
            raise write.conflict(f'{name}: locked. {row["locks"][harness]}')
        if harness == 'pi':
            pi_rows.append((row, on, name))
            continue
        step = link_step(state, row, harness, on)[1]
        changed = (f'{name}: {shown(state, state["places"][harness])} changed after the page loaded. Nothing changed; '
                   'load the page again.')
        if step is None:
            raise write.conflict(changed)
        if step['kind'] == 'unlink':
            try:
                lines = [['-', f'{name}: remove the link {shown(state, entry)} -> {os.readlink(entry)}']
                         for entry in step['entries']]
            except OSError:
                raise write.conflict(changed) from None
        else:
            # Two kit skills with the same folder name add the same link: the second would fail after the first.
            first = links.setdefault((harness, step['entry']), row['path'])
            if first != row['path']:
                raise write.conflict(f'The kit skills {first} and {row["path"]} both add the link '
                                     f'{shown(state, step["entry"])} for {page.HARNESS_LABELS[harness]}. Nothing '
                                     'changed; turn on one of them.')
            lines = [['+', f'{name}: add the link {shown(state, step["entry"])} -> {step["skill"]}']]
        steps.append({**step, 'name': Path(row['path']).name, 'labels': [name], 'lines': lines,
                      'place': state['places'][harness]})
    # The off record changes before the links, so a link change never comes without it.
    record = off_step(state, steps)
    steps = ([record] if record else []) + steps
    if not pi_rows:
        return steps
    entries = list(state['pi']['data'].get('skills') or [])
    old, lines = list(entries), []
    for row, on, name in pi_rows:
        entries, dropped, added = pi_entries(state, entries, row['folder'], on)
        parts = [f'drop "{item}"' for item in dropped] + [f'add "{item}"' for item in added]
        lines.append(['+' if on else '-', f'{name}: skills {", ".join(parts)}'])
    # The new list must turn each asked row over and leave each other row as it is.
    asked = {row['path']: on for row, on, _ in pi_rows}
    view = with_list(state, entries)
    for row in state['rows']:
        want = asked.get(row['path'], row['links']['pi'])
        if pi_now(state, row, view) != want:
            raise write.conflict(f'The new skills list would turn {row["name"]} ({row["path"]}) {word(not want)} for '
                                 'Pi. Nothing changed; edit the list by hand.')
    return [{'kind': 'pi', 'old': old, 'new': entries, 'labels': [name for _, _, name in pi_rows], 'lines': lines,
             'place': state['pi']['path']}] + steps


def places_text(state, steps):
    return ', '.join(dict.fromkeys(shown(state, step['place']) for step in steps))


def preview(config, body, home=None):
    """The answer of a preview: each changed row with its link or settings entry. No file changes."""
    changes, version = check_shape(body)
    state = read(config, home)
    steps = plan(state, resolve(state, changes), version)
    return {'file': 'skills', 'changed': True, 'path': places_text(state, steps),
            'diff': [line for step in steps for line in step['lines']]}


# ---------------------------------------------------------------------------
# The write
# ---------------------------------------------------------------------------
def off_text(names):
    """The bytes of the off record with the names {harness: set}."""
    data = {'version': OFF_VERSION, **{harness: sorted(names[harness]) for harness in LINK_PLACES}}
    return (json.dumps(data, indent=2) + '\n').encode('utf-8')


def off_put(state, old, new):
    """Replace the off record bytes `old` (None: no file) with `new` (None: remove the file). The folders below the home
    folder are checked again first, and each missing one is made for a write."""
    path = state['off']['path']
    why = off_folders(state['home'], path, create=new is not None)
    if why:
        raise write.conflict(f'The off record {shown(state, path)} cannot be used: {why}.')
    if new is not None:
        try:
            write.replace(path, old, new, 0o600)
        except write.Refusal:
            raise write.conflict(f'The off record {shown(state, path)} changed during the write.') from None
        return
    try:
        now = None if path.is_symlink() else path.read_bytes()
    except OSError:
        now = None
    if now != old:
        raise write.conflict(f'The off record {shown(state, path)} changed during the write.')
    os.unlink(path)


def off_undo(state, done, error):
    """(done, error) after a failed link step: the off record keeps only the changes of the link steps in `done`, or
    gets its old bytes back (no file when it had none). A failed write keeps the record step and joins the error."""
    record = next(step for step in done if step['kind'] == 'record')
    kept = off_step(state, [step for step in done if step['kind'] in ('link', 'unlink')])
    new = off_text(kept['names']) if kept else state['off']['raw']
    try:
        if new != record['text']:
            off_put(state, record['text'], new)
    except (write.Refusal, OSError) as failure:
        why = failure.message if isinstance(failure, write.Refusal) else failure.strerror or type(failure).__name__
        return done, (f'{error.rstrip(".")}. Save could not put the off record back, so it also keeps the change of '
                      f'each row that was not done: {why}')
    return [kept if step is record else step for step in done if kept or step is not record], error


def run(state, step):
    """Do one step. Returns the backup path of the Pi step, else None."""
    if step['kind'] == 'record':
        step['text'] = off_text(step['names'])
        off_put(state, state['off']['raw'], step['text'])
        return None
    if step['kind'] == 'pi':
        pi = state['pi']
        data = copy.deepcopy(pi['data'])
        data['skills'] = step['new']
        text = (write.serialize(data, 'pi') + pi['newline']).encode('utf-8')
        backup = write.write_backup(pi['path'], pi['raw'])
        write.replace(pi['path'], pi['raw'], text, pi['mode'])
        return backup
    if step['kind'] == 'unlink':
        for entry in step['entries']:
            # The entry must still be a link whose real path is the kit skill folder.
            if not entry.is_symlink() or page.real(entry) != step['skill']:
                raise write.conflict(f'{shown(state, entry)} is no link into the kit now.')
            os.unlink(entry)
        return None
    try:
        os.symlink(str(step['skill']), step['entry'])
    except FileExistsError:
        raise write.conflict(f'The name {shown(state, step["entry"])} is taken now.') from None
    return None


def save(config, body, home=None):
    """The answer of a save: the done and the not-done changes, each asked row with its new state and the rows whose
    state did not change as asked, or a refusal when nothing changed."""
    changes, version = check_shape(body)
    # The list check comes before a lock: a request with a skill outside the list never takes one.
    resolve(read(config, home), changes)
    pi = any(item['harness'] == 'pi' for item in changes)
    where = page.places(config, home)
    with write.WRITE_LOCK, (write.pi_lock(page.settings_files(where)['pi']) if pi else contextlib.nullcontext()):
        state = read(config, home)
        rows = resolve(state, changes)
        steps = plan(state, rows, version)
        done, rest, backup, error = [], [], None, None
        for index, step in enumerate(steps):
            try:
                backup = run(state, step) or backup
            except (write.Refusal, OSError) as failure:
                error = (failure.message if isinstance(failure, write.Refusal)
                         else f'{"; ".join(step["labels"]) or shown(state, step["place"])}: '
                              f'{failure.strerror or type(failure).__name__}')
                rest = steps[index:]
                break
            done.append(step)
        # The record step comes before the links: after a failed link step it keeps only the done links.
        if error and step['kind'] in ('link', 'unlink') and any(one['kind'] == 'record' for one in done):
            done, error = off_undo(state, done, error)
        if error and not done:
            raise write.conflict(error)
        after = {row['path']: row for row in read(config, home)['rows']}
    states = [(row, harness, on, (after.get(row['path']) or {}).get('links', {}).get(harness))
              for row, harness, on in rows]
    return {'file': 'skills', 'changed': True, 'path': places_text(state, steps),
            'diff': [line for step in done for line in step['lines']],
            'done': [name for step in done for name in step['labels']],
            'notDone': [name for step in rest for name in step['labels']],
            'failed': [label(row, harness, on) for row, harness, on, now in states if now != on],
            'rows': [{'skill': row['path'], 'harness': harness, 'on': now} for row, harness, _, now in states],
            'backup': shown(state, backup) if backup else None, 'error': error}

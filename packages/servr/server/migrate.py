"""`servr migrate`: the one copy of a host from the folders of the artifacts server of an earlier kit version.

An earlier kit version named the server `artifacts`: its folders were `tenant-artifacts` in the config, state and
data homes. servr reads only its own folders (`tenant-servr` for the config and the state, `tenant-artifactr` for the
store), so a host runs this command one time after the update. It copies; it deletes, moves and stops nothing (with
--stop-old it stops only the old server, after the proofs of `old_server`).

- The config folder: only the files of the server (OWNED). The old folder can also hold the tokens of the hosted
  artifact service (`artifact-token`, `*-edit-token`); they are no file of the server and stay where they are.
- The state folder: no file. `server.json`, `server.log`, `lock`, `cli-token` and `events-token` belong to one run of
  the stopped old server, and the next `servr start` writes new ones.
- The store: the whole folder, with its modes.

Each copy keeps the modes (and the times); a link inside the old config or store stays a link. In the copy of
`admin-login.json`, the Bitwarden item name and the Vault path get the new names, and the key file of the file store
names its copy; in `memory-sources.json`, each file field of a source (FILE_FIELDS) names its copy. A path is renamed
only in these fields and only when the migration copies its file; each other path into the old config folder stays
as it is (a `kept:` line), and it stays valid because the old folder stays. The owner renames the Bitwarden item or
moves the Vault secret; this command runs neither `bw` nor `vault`.

The checks come before the first copy: a target folder or target item that is a link, a source and a target folder
that overlap, a target that holds other content (also an empty file), a rewrite input that is not valid JSON or a
link out of the old config folder stop the whole run. A target with the content of its copy counts as done, so a
second run changes nothing. Each final file comes with an exclusive create, and a folder comes in one rename after a
check directly before it, so a target that appears after the checks is never replaced. Python 3 standard library
only.
"""
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

import artifactr_store as store_lib
import cli_shared
from cli_shared import Stop

OLD_SERVICE = 'tenant-artifacts'
OWNED = ('config.json', 'admin-login.json', 'admin-key', 'memory-sources.json', 'memory-secrets')
# The record of the old server run, which its `off` read: {"pid": ..., "port": ...}.
OLD_STATE = 'server.json'
# The program of the old server: its CLI started `python3 -B <package>/server/artifacts_server.py --port N`.
OLD_PROGRAM = 'artifacts_server.py'
PYTHON_NAME = re.compile(r'python(?:\d+(?:\.\d+)*t?)?', re.IGNORECASE)
STOP_WAIT = 10
# The config files whose copy gets the new names: they must be valid JSON.
REWRITTEN = ('admin-login.json', 'memory-sources.json')
# The fields of a source in memory-sources.json that hold the path of a file (packages/memory, lib/adapters).
FILE_FIELDS = ('apiKeyFile', 'credentialFile')
# The names of the old Bitwarden item and Vault path (key_store.py of the earlier version) and the new ones.
OLD_ITEM, NEW_ITEM = 'tenant-artifacts admin (', 'tenant-servr admin ('
OLD_PATH, NEW_PATH = 'tenant-artifacts/', 'tenant-servr/'


def home(name, default):
    return store_lib.absolute_env(name) or Path.home() / default


def old_folders():
    """(config, state, store) of the earlier version, by the same XDG rule as store_lib."""
    return (home('XDG_CONFIG_HOME', '.config') / OLD_SERVICE, home('XDG_STATE_HOME', '.local/state') / OLD_SERVICE,
            home('XDG_DATA_HOME', '.local/share') / OLD_SERVICE / 'store')


def port_in(path):
    """The port of the config file `path`, or the default when the file or its value is absent or not valid."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        port = data.get('port', store_lib.DEFAULT_PORT) if isinstance(data, dict) else None
    except (OSError, ValueError):
        return store_lib.DEFAULT_PORT
    return port if type(port) is int and 1 <= port <= 65535 else store_lib.DEFAULT_PORT


# ---------------------------------------------------------------------------
# A running server
# ---------------------------------------------------------------------------
def running(ports):
    """[(port, service, pid, uid)] of each server of the old or the new name that answers /healthz on `ports`."""
    found = []
    for port in sorted(set(ports)):
        data = cli_shared.healthz(port)
        if isinstance(data, dict) and data.get('service') in (OLD_SERVICE, store_lib.SERVICE):
            found.append((port, data['service'], data.get('pid'), data.get('uid')))
    return found


def manual_steps(port, again='servr migrate'):
    return (f"find the process that listens on port {port} with ss -ltnp 'sport = :{port}' (Linux) or "
            f'lsof -nP -iTCP:{port} -sTCP:LISTEN (macOS), end it with kill <PID>, then run {again} again')


def refusal(port, service, pid):
    if service == store_lib.SERVICE:
        return f'servr runs on port {port} (pid {pid}): stop it first with servr off, then run servr migrate again'
    return (f'the artifacts server of an earlier kit version runs on port {port} (pid {pid}): stop it first with '
            'servr migrate --stop-old (it signals only a proven old server), or by hand: ' + manual_steps(port))


def process_facts(pid):
    """([the user IDs], [the words of the command line], exact) of the process `pid`, read from the operating system
    (not from an answer of the server), or None: /proc on Linux (exact is True), `ps` elsewhere (exact is False)."""
    proc = Path('/proc') / str(pid)
    if os.path.isdir('/proc/self'):
        try:
            status = (proc / 'status').read_text(encoding='utf-8', errors='replace')
            raw = (proc / 'cmdline').read_bytes()
        except OSError:
            return None
        parts = raw.split(b'\0')
        if parts[-1] == b'':
            parts.pop()
        words = [os.fsdecode(word) for word in parts]
        # Uid: real, effective, saved, file system.
        line = next((line.split() for line in status.splitlines() if line.startswith('Uid:')), [])
        return ([int(value) for value in line[1:3]], words, True) if len(line) >= 3 else None
    try:
        done = subprocess.run(['ps', '-ww', '-o', 'uid=,command=', '-p', str(pid)], capture_output=True, text=True,
                              timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    fields = done.stdout.strip().split(None, 1)
    if done.returncode or len(fields) != 2 or not fields[0].isdigit():
        return None
    return [int(fields[0])], fields[1].split(), False


def mac_arguments(pid):
    """The exact argument list of the process `pid` from the macOS kernel, or None. `ps` joins the arguments with spaces,
    so its text cannot prove one of them."""
    if sys.platform != 'darwin':
        return None
    try:
        # CTL_KERN, KERN_PROCARGS2: argc, the executable, padding, argv. The read stops before the environment.
        mib = (ctypes.c_int * 3)(1, 49, pid)
        buffer = ctypes.create_string_buffer(os.sysconf('SC_ARG_MAX'))
        size = ctypes.c_size_t(len(buffer))
        if ctypes.CDLL(None).sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) or size.value < 4:
            return None
        count = int.from_bytes(buffer.raw[:4], sys.byteorder)
        words = buffer.raw[4:size.value].partition(b'\0')[2].lstrip(b'\0').split(b'\0', count)
    except (AttributeError, OSError, ValueError):
        return None
    return [os.fsdecode(word) for word in words[:-1]] if len(words) == count + 1 > 1 else None


def python_script(words):
    """The script argument of a Python interpreter command line, or None when `words` starts with no Python
    interpreter or runs no script (for example `-c`, `-m`, or `-`)."""
    if not words or not PYTHON_NAME.fullmatch(os.path.basename(words[0])):
        return None
    index = 1
    while index < len(words):
        word = words[index]
        if word == '-':
            return None
        if word == '--':
            return words[index + 1] if index + 1 < len(words) else None
        if not word.startswith('-'):
            return word
        if word.startswith('--'):
            index += 2 if word == '--check-hash-based-pycs' else 1
            continue
        skip = 1
        for pos, flag in enumerate(word[1:], 1):
            if flag in ('c', 'm'):
                return None
            if flag in ('W', 'X'):
                if pos == len(word) - 1:
                    skip = 2
                break
        index += skip
    return None


def old_server(state):
    """((pid, port), None) of the old server that --stop-old may signal, or (None, the reason). Each proof must hold:
    the old state file names a PID and a port; the server that answers /healthz on that port has the old service name
    and that PID; the operating system shows that the process of the PID belongs to this user and that its command
    line runs the old server program as its Python script. The `ps` text of a system without /proc keeps no argument
    borders, so it is no proof: there the owner stops the old server by hand."""
    try:
        record = json.loads((state / OLD_STATE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        record = None
    pid, port = (record.get('pid'), record.get('port')) if isinstance(record, dict) else (None, None)
    if not (cli_shared.valid_pid(pid) and type(port) is int and 1 <= port <= 65535):
        return None, f'the old state file {state / OLD_STATE} names no PID and port'
    data = cli_shared.healthz(port)
    if not (isinstance(data, dict) and data.get('service') == OLD_SERVICE and data.get('pid') == pid):
        return None, f'no server of the name {OLD_SERVICE} with pid {pid} answers /healthz on port {port}'
    facts = process_facts(pid)
    if facts is None:
        return None, f'the operating system shows no process {pid}'
    uids, words, exact = facts
    if not uids or any(uid != os.getuid() for uid in uids):
        return None, f'the process {pid} belongs to another user'
    if not exact:
        return None, (f'this system gives no exact command line of the process {pid}, so nothing proves that it runs '
                      f'{OLD_PROGRAM}')
    script = python_script(words)
    if not script or os.path.basename(script) != OLD_PROGRAM:
        return None, f'the command line of the process {pid} does not run {OLD_PROGRAM} as its Python script'
    return (pid, port), None


def stop_old(pid, port):
    """Send SIGTERM to the proven old server (see `old_server`) and wait until /healthz on `port` no longer names
    its PID. Returns a line for the user."""
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + STOP_WAIT
    while time.monotonic() < deadline and (cli_shared.healthz(port, timeout=1) or {}).get('pid') == pid:
        time.sleep(0.1)
    if (cli_shared.healthz(port, timeout=1) or {}).get('pid') == pid:
        raise Stop(3, f'stop-old: pid {pid} did not stop in {STOP_WAIT} s; nothing copied')
    return f'stop-old: stopped the old server (pid {pid}) on port {port}'


# ---------------------------------------------------------------------------
# The content of a copy
# ---------------------------------------------------------------------------
def inside(path, folder):
    """True when the path `path` is the folder `folder` or lies inside it (both absolute)."""
    return os.path.commonpath([path, folder]) == folder


def copied_file(value, old_config, copied):
    """The part of the path `value` below the old config folder when the migration copies that file, else None:
    when its first part is no planned item (`copied`), the path is not plain, the file is no regular file, or a link
    leads to it (the copy keeps the link, and from the new folder a link can lead elsewhere)."""
    prefix = str(old_config) + '/'
    relative = value[len(prefix):] if value.startswith(prefix) else ''
    if not relative or os.path.normpath(value) != value or relative.split('/')[0] not in copied:
        return None
    if os.path.realpath(value) != os.path.join(os.path.realpath(old_config), relative) or not os.path.isfile(value):
        return None
    return relative


def renamed_item(item):
    """A store reference of the verifier with the new Bitwarden or Vault name, and a note for the owner, or None."""
    if not isinstance(item, dict):
        return item, None
    item = dict(item)
    kind = item.get('kind')
    if kind == 'bitwarden' and isinstance(item.get('name'), str) and item['name'].startswith(OLD_ITEM):
        old = item['name']
        item['name'] = NEW_ITEM + old[len(OLD_ITEM):]
        return item, f'rename the Bitwarden item "{old}" to "{item["name"]}" by hand (the key stays)'
    if kind == 'vault' and isinstance(item.get('path'), str) and item['path'].startswith(OLD_PATH):
        old = item['path']
        item['path'] = NEW_PATH + old[len(OLD_PATH):]
        mount = item.get('mount', 'kv')
        return item, f'move the Vault secret {mount}/{old} to {mount}/{item["path"]} by hand (the key stays)'
    return item, None


def path_fields(name, data):
    """[(label, container, key)] of each known path field of the config file `name`: in admin-login.json the key
    file of the file store (also in a pending rotation), in memory-sources.json the FILE_FIELDS of each source."""
    found = []
    if name == 'admin-login.json' and isinstance(data, dict):
        for label, item in (('store', data.get('store')),
                            ('pending.store', (data.get('pending') or {}).get('store')
                             if isinstance(data.get('pending'), dict) else None)):
            if isinstance(item, dict) and item.get('kind') == 'file':
                found.append((label + '.path', item, 'path'))
    if name == 'memory-sources.json' and isinstance(data, dict) and isinstance(data.get('sources'), list):
        for index, source in enumerate(data['sources']):
            for key in FILE_FIELDS if isinstance(source, dict) else ():
                found.append((f'sources[{index}].{key}', source, key))
    return found


def old_strings(value, old_config, label=''):
    """[(label, string)] of each string in `value` that names a path in the old config folder."""
    if isinstance(value, dict):
        return [found for key, inner in value.items()
                for found in old_strings(inner, old_config, f'{label}.{key}' if label else str(key))]
    if isinstance(value, list):
        return [found for index, inner in enumerate(value)
                for found in old_strings(inner, old_config, f'{label}[{index}]')]
    if isinstance(value, str) and value.startswith(str(old_config) + '/'):
        return [(label, value)]
    return []


def content(name, raw, old_config, new_config, copied):
    """(the bytes of the copy of the config file `name`, the notes for the owner, the `kept:` lines). Unchanged
    bytes stay as they are. A file of REWRITTEN that is not valid JSON raises ValueError."""
    if name not in REWRITTEN:
        return raw, [], []
    data = json.loads(raw.decode('utf-8'))
    new, notes = json.loads(raw.decode('utf-8')), []
    if name == 'admin-login.json' and isinstance(new, dict):
        for holder in (new, new.get('pending')):
            if isinstance(holder, dict) and 'store' in holder:
                holder['store'], note = renamed_item(holder['store'])
                notes += [note] if note and note not in notes else []
    fields = path_fields(name, new)
    for _, container, key in fields:
        relative = copied_file(container[key], old_config, copied) if isinstance(container.get(key), str) else None
        if relative:
            container[key] = str(new_config / relative)
    known = {label for label, _, _ in fields}
    kept = [f'{name} {label}: {value} (' + ('the migration does not copy that file' if label in known
                                            else 'no known path field') + '; the old folder stays in place)'
            for label, value in old_strings(new, old_config)]
    if new == data:
        return raw, notes, kept
    return (json.dumps(new, indent=2) + '\n').encode('utf-8'), notes, kept


# ---------------------------------------------------------------------------
# A tree with its modes
# ---------------------------------------------------------------------------
def shape(path):
    """The comparable form of the file, the link or the folder at `path`: kind, mode, bytes or target, children."""
    info = os.lstat(path)
    mode = stat.S_IMODE(info.st_mode)
    if stat.S_ISLNK(info.st_mode):
        return ('link', os.readlink(path))
    if stat.S_ISREG(info.st_mode):
        return ('file', mode, Path(path).read_bytes())
    if stat.S_ISDIR(info.st_mode):
        return ('dir', mode, {name: shape(os.path.join(path, name)) for name in sorted(os.listdir(path))})
    return ('other', mode)


def copy_tree(source, target):
    """Copy the file, the link or the folder `source` to the new path `target` with its modes and times."""
    info = os.lstat(source)
    if stat.S_ISLNK(info.st_mode):
        os.symlink(os.readlink(source), target)
        return
    if stat.S_ISDIR(info.st_mode):
        os.mkdir(target, 0o700)
        for name in sorted(os.listdir(source)):
            copy_tree(os.path.join(source, name), os.path.join(target, name))
    elif stat.S_ISREG(info.st_mode):
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            with open(source, 'rb') as origin:
                shutil.copyfileobj(origin, handle)
    else:
        raise Stop(2, f'{source} is no file, link or folder')
    os.chmod(target, stat.S_IMODE(info.st_mode))
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def write_new(source, target, raw):
    """Write the bytes `raw` to the new file `target` (an exclusive create) with the mode and the times of the file
    `source` (through a link of the old config folder)."""
    info = os.stat(source)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(raw)
            os.fchmod(handle.fileno(), stat.S_IMODE(info.st_mode))
    except OSError:
        os.unlink(target)  # only the part file that this call made
        raise
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def place(source, target, raw, into):
    """Copy `source` (or the bytes `raw`) to `target`, which the plan found absent (or, with `into`, an empty
    folder). A file or a link comes with an exclusive create. A folder comes complete in a scratch folder beside the
    target, then in one rename after a check directly before it: the rename fails on a folder that is no longer
    empty, and the check fails on each target that appeared after the plan."""
    if raw is not None:
        write_new(source, target, raw)
        return
    if not stat.S_ISDIR(os.lstat(source).st_mode):
        copy_tree(source, target)
        return
    scratch = Path(tempfile.mkdtemp(prefix='.migrate-', dir=target.parent))
    try:
        part = scratch / target.name
        copy_tree(source, part)
        still = ((os.path.isdir(target) and not os.path.islink(target) and not os.listdir(target)) if into
                 else not os.path.lexists(target))
        if not still:
            raise FileExistsError(errno.EEXIST, 'the target changed after the plan')
        os.rename(part, target)
    finally:
        # Only the scratch folder of this call: it is empty after the rename.
        shutil.rmtree(scratch, ignore_errors=True)


def target_folder(old, new):
    """Check directly before a write that the target folder `new` is no link; create it with the mode of the
    folder `old` when it is absent."""
    if os.path.islink(new):
        raise FileExistsError(errno.EEXIST, f'{new} became a symbolic link after the plan')
    if not os.path.lexists(new):
        new.mkdir(mode=0o700, parents=True)
        os.chmod(new, stat.S_IMODE(os.stat(old).st_mode))


# ---------------------------------------------------------------------------
# The stale links of the earlier version
# ---------------------------------------------------------------------------
def pi_settings():
    agent = store_lib.absolute_env('PI_CODING_AGENT_DIR') or Path.home() / '.pi/agent'
    return agent / 'settings.json'


def stale():
    """The links and entries of the earlier version that this command leaves: (path or entry, what to do)."""
    found = []
    homes = (Path.home() / '.local/bin/artifacts', Path.home() / '.claude/skills/artifacts',
             Path.home() / '.claude/skills/artifacts-server', Path.home() / '.gemini/config/skills/artifacts',
             Path.home() / '.gemini/config/skills/artifacts-server',
             Path.home() / '.gemini/config/rules/tenant-kit-artifacts.md',
             home('XDG_CACHE_HOME', '.cache') / 'claude-pi-footer/artifacts.json')
    found += [str(path) for path in homes if os.path.lexists(path)]
    try:
        packages = json.loads(pi_settings().read_text(encoding='utf-8')).get('packages', [])
    except (OSError, ValueError, AttributeError):
        packages = []
    for entry in packages if isinstance(packages, list) else []:
        source = entry.get('source') if isinstance(entry, dict) else entry
        if isinstance(source, str) and source.rstrip('/').endswith('/packages/artifacts'):
            found.append(f'the Pi package entry {source} in {pi_settings()}')
    return found


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------
def plan():
    """(the old folders, [(label, source, target, raw or None, notes, kept lines)] of each copy, [refusals]). A refusal
    is a rewrite input that is not valid JSON, or a link out of the old config folder."""
    old_config, old_state, old_store = old_folders()
    new_config = store_lib.config_path().parent
    copied = {name for name in OWNED if os.path.lexists(old_config / name)}
    items, refusals = [], []
    for name in OWNED:
        source = old_config / name
        if name not in copied:
            continue
        raw, notes, kept = None, [], []
        if name in REWRITTEN:
            real = os.path.realpath(source)
            if not inside(real, os.path.realpath(old_config)):
                refusals.append(f'{source} is a link to a place outside the old config folder {old_config}; put '
                                'the file there or move the link away')
                continue
            try:
                raw, notes, kept = content(name, Path(real).read_bytes(), old_config, new_config, copied)
            except (OSError, ValueError):
                refusals.append(f'{source} is no readable file of valid JSON; fix it or move it away')
                continue
        elif os.path.isfile(source) and not os.path.islink(source):
            raw = source.read_bytes()
        items.append((name, source, new_config / name, raw, notes, kept))
    if os.path.lexists(old_store):
        items.append(('store', old_store, store_lib.store_dir(), None, [], []))
    return (old_config, old_state, old_store), items, refusals


def expected(source, raw):
    """The comparable form of the copy of `source`."""
    if raw is None:
        return shape(source)
    return ('file', stat.S_IMODE(os.stat(source).st_mode), raw)


def checks(items, old_config, old_store, old_state=None):
    """([work: (label, source, target, raw, into)], [done targets], [refusals]) of the planned copies. Each target
    folder and each target item that is a link is a refusal (a target link with the content of its copy is done:
    no write goes through it), and so is an old folder that overlaps any target folder, and each existing target
    with other content: also an empty file, or an empty folder at the place of a file. Only the top folder of a
    folder copy may be an existing empty folder."""
    new_config, new_store = store_lib.config_path().parent, store_lib.store_dir()
    new_data = new_store.parent
    refusals = []
    for folder in (new_config, new_data):
        if os.path.islink(folder):
            refusals.append(f'{folder} is a symbolic link; the copy would write behind it; move it away')
    for source in dict.fromkeys((old_config, old_state, old_store)):
        if source is None or not os.path.lexists(source):
            continue
        real_source = os.path.realpath(source)
        for target in (new_config, new_data, new_store):
            real_target = os.path.realpath(target)
            if inside(real_source, real_target) or inside(real_target, real_source):
                refusals.append(f'{source} and {target} are the same folder or one lies inside the other (real '
                                f'paths {real_source} and {real_target})')
    if refusals:
        return [], [], refusals
    work, done = [], []
    for label, source, target, raw, _, _ in items:
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            work.append((label, source, target, raw, False))
            continue
        except NotADirectoryError:
            refusals.append(f'a part of the path {target} is a file, not a folder; move it away')
            continue
        want = expected(source, raw)
        if shape(target) == want:
            done.append(target)
        elif stat.S_ISLNK(info.st_mode):
            refusals.append(f'{target} is a symbolic link; the copy would write behind it; move it away')
        elif stat.S_ISDIR(info.st_mode) and want[0] == 'dir' and not os.listdir(target):
            work.append((label, source, target, raw, True))
        else:
            refusals.append(f'{target} holds other content than the copy of {label}; move it away or merge it by '
                            'hand')
    return work, done, refusals


def migrate(dry_run=False, stop_old_server=False):
    old_config, old_state, old_store = old_folders()
    if not any(os.path.lexists(path) for path in (old_config, old_state, old_store)):
        print(f'migrate: nothing to copy: no folder {OLD_SERVICE} of an earlier kit version in the config, state or '
              'data home')
        if stop_old_server:
            print('stop-old: did nothing because no old installation exists; no signal sent')
        return 0
    # The configured ports: of the old config (its default when absent), and of the new config when it exists. The
    # copy gives the new config the old port.
    ports = [port_in(old_config / 'config.json')] + ([port_in(store_lib.config_path())]
                                                     if os.path.lexists(store_lib.config_path()) else [])
    code, stopping = 0, None
    if stop_old_server:
        proof, reason = old_server(old_state)
        if proof is None:
            message = (f'stop-old: {reason}; no signal sent; stop the old server by hand: '
                       + manual_steps(ports[0], 'servr migrate without --stop-old'))
            if not dry_run:
                raise Stop(3, message + '; nothing copied')
            print('refused (a real run): ' + message)
            code = 3
        elif dry_run:
            stopping = proof
            print(f'stop-old (a real run): would stop the old server (pid {proof[0]}) on port {proof[1]}')
        else:
            print(stop_old(*proof))
    for port, service, pid, _ in running(ports):
        if stopping == (pid, port) and service == OLD_SERVICE:
            continue  # the real run stops it first
        if not dry_run:
            raise Stop(3, refusal(port, service, pid) + '; nothing copied')
        print('refused (a real run): ' + refusal(port, service, pid))
        code = 3
    _, items, refusals = plan()
    work, done, conflicts = checks(items, old_config, old_store, old_state)
    refusals += conflicts
    for line in refusals:
        print('refused: ' + line)
    if refusals:
        if not dry_run:
            raise Stop(2, f'{len(refusals)} refusal(s) before the first copy; nothing copied')
        code = max(code, 2)
    word = 'would copy' if dry_run else 'copied'
    copied = []
    for label, source, target, raw, into in work:
        if not dry_run:
            try:
                target_folder(old_store.parent if label == 'store' else old_config, target.parent)
                place(source, target, raw, into)
            except (OSError, Stop) as error:
                reason = str(error) if isinstance(error, Stop) else error.strerror or type(error).__name__
                raise Stop(2, f'cannot copy {source} to {target}: {reason}; copied '
                              f'before it: {", ".join(copied) or "nothing"}; these copies stay, and a new run goes on '
                              'after them') from None
            copied.append(str(target))
        print(f'{word}: {source} -> {target}' + (' (new names inside)' if raw is not None and
                                                   raw != Path(os.path.realpath(source)).read_bytes() else ''))
    for target in done:
        print(f'already migrated: {target}')
    print(f'state: nothing to copy from {old_state}: server.json, the tokens, the lock and the log belong to the '
          'stopped old server')
    if os.path.isdir(old_config):
        for name in sorted(os.listdir(old_config)):
            if name not in OWNED:
                print(f'left: {old_config / name} (no file of the server, for example a token of the hosted '
                      'artifact service)')
    notes, kept = [], []
    for item in items:
        notes += [note for note in item[4] if note not in notes]
        kept += item[5]
    for line in kept:
        print('kept: ' + line)
    for note in notes:
        print('owner: ' + note)
    for entry in stale():
        print(f'stale: {entry} (of the earlier kit version; this command removes nothing)')
    if not dry_run and not work and not refusals:
        print('migrate: already migrated; nothing changed')
    elif dry_run:
        print('migrate: a dry run; nothing changed')
    return code

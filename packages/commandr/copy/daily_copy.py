#!/usr/bin/env python3
"""A dated copy of folders of another machine: `commandr copy run`, `commandr copy status` and `commandr copy restore`.

The target folder holds its mark, with the last failure, and one folder for each copy:

    <to>/commandr-copy.json          the mark of the target: its ID, the machine and the folders that it copies
    <to>/2026-01-31T233000Z/         a finished copy: copy.json (its own mark), list.json and data/<name>/
    <to>/partial-2026-01-31T.../     a copy that grows, or an old one that goes away

`list.json` names each entry of the copy, and copy.json holds the hash of that list. A copy gets its dated name as the
last step. Only a folder whose mark has its name and the ID of the target is renamed or removed. An unchanged file is a
hard link to the same file in the copy before. For this reason nothing here changes a file inside a copy.
"""
import argparse
from contextlib import contextmanager, suppress
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "watch"))
from readers import BadInput, NAME, clean, epoch, iso, number, read_json, store  # noqa: E402

DEFAULTS = {"keep": 7, "exclude": [], "freeGB": 20}
KIND = "commandr-copy"
MARK, COPY_MARK, LIST = "commandr-copy.json", "copy.json", "list.json"
MOUNTS = "/proc/self/mountinfo"  # Linux; it also names bind mounts, which have the same device number.
DATED = re.compile(r"\d{4}-\d\d-\d\dT\d{6}Z")
PARTIAL = "partial-"
OLD = 36 * 3600  # seconds: a daily copy that is older missed a day
TRIES = 3
LOCK_WAIT = 10  # seconds
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
SSH = "ssh -oBatchMode=yes -oConnectTimeout=20 -oServerAliveInterval=30 -oServerAliveCountMax=4"
CAUSES = {  # exit codes of rsync; its own messages go to stderr and never into a file
    11: "a file could not be written here", 12: "the connection ended, or rsync is missing or too old there",
    20: "rsync was stopped", 23: "a folder or a file could not be read", 24: "files went away during each try",
    30: "no data came in time", 35: "no connection in time", 127: "rsync is missing on the other machine",
    255: "SSH could not connect or log in",
}


class NotSet(BadInput):
    pass


class Failed(Exception):
    """This run made no copy. The text is the cause."""


class Stopped(Exception):
    """A signal asked this program to end."""


def say(text):
    print(f"commandr copy: {text}", file=sys.stderr)


def gb(value):
    return f"{value / 1e9:.1f} GB"


# Settings

def settings():
    path = os.path.join(store(), "settings.json")
    found, cause = read_json(path)
    if cause:
        raise BadInput(f"{path}: {cause}")
    given = (found or {}).get("copy")
    if given is None:
        raise NotSet(f"{path}: `copy` is not set, see the README")

    def need(true, text):
        if not true:
            raise BadInput(f"{path}: cannot use `copy`: {text}")

    def plain(value):
        return isinstance(value, str) and value.isprintable()  # No line break, no control character, no half character.

    need(isinstance(given, dict), "it must be an object")
    names = {"machine", "folders", "to", *DEFAULTS}
    need(not given.keys() - names, f"it takes only {', '.join(sorted(names))}")
    config = {**DEFAULTS, **given}
    machine, folders, to = (config.get(name) for name in ("machine", "folders", "to"))
    need(isinstance(machine, str) and NAME.fullmatch(machine), "`machine` must be the SSH name of the other machine")
    need(isinstance(folders, dict) and folders, "`folders` must give each folder a short name")
    for name, folder in folders.items():
        need(NAME.fullmatch(name), "a name in `folders` has only letters, digits, `.`, `_` and `-`")
        parts = folder.split("/") if plain(folder) else []
        # rsync on the other machine expands *, ? and [ in a path, also when no shell sees it.
        need(parts and parts[0] in ("", "~") and any(parts[1:]) and not {".", ".."} & set(parts)
             and not set("*?[]\\") & set(folder), f"`folders.{name}` must be a full path or begin with ~/, "
             "without `..`, *, ?, [, ] and \\")
    need(plain(to) and (to.startswith("/") or to.startswith("~/")), "`to` must be a full path or begin with ~/")
    keep, free = config["keep"], config["freeGB"]
    need(isinstance(keep, int) and not isinstance(keep, bool) and keep >= 1, "`keep` must be a whole number above 0")
    need(number(free) and free >= 0, "`freeGB` must be a number")
    need(isinstance(config["exclude"], list) and all(
        plain(one) and one.strip() and not re.match(r"[-+!] |!$", one) for one in config["exclude"]),
        "`exclude` must be a list of rsync patterns")
    config["to"] = os.path.normpath(os.path.expanduser(to))
    return config


# Files. A function here follows no link in the last part of a path.

def write_json(path, value):
    """Replace the file as a whole and give the SHA-256 of what was written."""
    data = (json.dumps(value) + "\n").encode()
    fd, new = tempfile.mkstemp(dir=os.path.dirname(path), prefix="new-")  # Random name, exclusive, follows no link.
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(new, path)
    finally:
        with suppress(FileNotFoundError):  # It is there only when the rename did not happen.
            os.unlink(new)
    return hashlib.sha256(data).hexdigest()


def sync_folder(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def is_folder(path):
    """Whether this is a folder and not a link to one."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except FileNotFoundError:
        return False


def digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def tree(root):
    """Each entry below the folder as (path from there, its lstat). An unreadable folder is an error."""
    if not is_folder(root):
        raise NotADirectoryError(errno.ENOTDIR, "a folder is missing")
    todo = [""]
    while todo:
        folder = todo.pop()
        with os.scandir(os.path.join(root, folder)) as entries:
            for entry in entries:
                path, info = os.path.join(folder, entry.name), entry.stat(follow_symlinks=False)
                yield path, info
                if stat.S_ISDIR(info.st_mode):
                    todo.append(path)


def describe(path, info):
    """Kind, size and link target of one entry."""
    kind = {stat.S_IFDIR: "folder", stat.S_IFREG: "file", stat.S_IFLNK: "link"}.get(stat.S_IFMT(info.st_mode), "other")
    return [kind, info.st_size if kind == "file" else 0, os.readlink(path) if kind == "link" else None]


def make_list(data):
    """All entries of a copy: {path: [kind, size, link target, SHA-256]}. An entry that cannot be read is an error."""
    found = {}
    for path, info in tree(data):
        full = os.path.join(data, path)
        row = describe(full, info)
        if row[0] == "other":
            raise Failed("the copy has an entry that is no file, folder or link")
        found[path] = [*row, digest(full) if row[0] == "file" else None]
    return found


def differences(told, data, content):
    """The paths that are not as the list tells. Without `content`, a file must only have its size and be readable."""
    seen = set()
    for path, info in tree(data):
        seen.add(path)
        full, row = os.path.join(data, path), told.get(path)
        try:
            same = row and describe(full, info) == row[:3] and (
                row[0] != "file" or (digest(full) == row[3] if content else os.access(full, os.R_OK)))
        except OSError:
            same = False
        if not same:
            yield path
    yield from told.keys() - seen


# The target

def target(config, make=False):
    """The real path of the target, or None when nothing is there yet. All refusals that hold with and without a mark."""
    to = config["to"]
    if os.path.islink(to):
        refuse(to, "the target must not be a link")
    real, home = os.path.realpath(to), os.path.realpath(os.path.expanduser("~"))
    if os.path.commonpath([real, home]) == real:
        refuse(to, "the target must not be the home folder, a folder above it or the root")
    if not os.path.lexists(real):
        if not make:
            return None
        if not os.path.isdir(os.path.dirname(real)):  # A drive that is not mounted looks like this.
            raise BadInput(f"{os.path.dirname(real)}: this folder does not exist")
        os.makedirs(real, 0o700, exist_ok=True)
    if not is_folder(real):
        refuse(to, "the target is not a folder")
    if os.lstat(real).st_uid != os.geteuid():
        refuse(to, "the target belongs to another user")
    if os.path.lexists(os.path.join(real, ".git")):
        refuse(to, "the target is a repository")
    return real


def refuse(to, text):
    raise BadInput(f"{to}: {text}. Use a new target: name an empty or a new folder in `to`")


@contextmanager
def locked(to, how, wait=LOCK_WAIT):
    """Whether this program has the lock of the target. It is on the folder itself, so nothing is written for it."""
    fd = os.open(to, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        end, held = time.monotonic() + wait, False
        while not held:
            try:
                fcntl.flock(fd, how | fcntl.LOCK_NB)
                held = True
            except BlockingIOError:
                if time.monotonic() >= end:
                    break
                time.sleep(0.2)
        yield held
    finally:
        os.close(fd)


def read_own(path):
    """A mark of this program and None, or None and the cause; (None, None) when there is no file."""
    mark, cause = read_json(path) if not os.path.islink(path) else (None, "it is a link")
    if mark and (mark.get("kind") != KIND or mark.get("v") != 1):
        return None, "not one of this version"
    return mark, cause


def read_target(to, config, make=False):
    """The mark of the target, or None when it is empty. A target of someone else or of another source is refused."""
    if target(config) != to:  # Again, now under the lock: a mark says who made the folder, not what it is today.
        refuse(config["to"], "the target was changed a moment ago")
    path = os.path.join(to, MARK)
    mark, cause = read_own(path)
    if cause:
        refuse(to, f"its mark {MARK}: {cause}")
    source = {name: config[name] for name in ("machine", "folders")}
    if mark is None:
        if os.listdir(to):
            refuse(to, f"the folder is not empty and has no mark {MARK}")
        if make:
            os.chmod(to, 0o700)
            mark = {"kind": KIND, "v": 1, "id": secrets.token_hex(16), **source, "last_failure": None}
            write_json(path, mark)
            sync_folder(to)
    elif not isinstance(mark.get("id"), str) or not mark["id"]:
        refuse(to, f"its mark {MARK} has no ID")
    elif {name: mark.get(name) for name in source} != source:
        refuse(to, "it holds copies of another machine, or of other folders than the settings name now")
    return mark


def read_mark(folder, own=None):
    """The mark of a copy, or None when it is not one that this program made under this name. With `own`, the mark of a
    target, the ID and the source must be the same too. The counts in it are compared in `read_list`."""
    name = os.path.basename(folder)
    mark = read_own(os.path.join(folder, COPY_MARK))[0] if is_folder(folder) else None
    if not mark or mark.get("name") != name.removeprefix(PARTIAL) or own and mark.get("target") != own["id"]:
        return None
    started = epoch(mark.get("started_at"))
    if started is None or dated(started) != mark["name"]:
        return None
    if not name.startswith(PARTIAL):
        folders = mark.get("folders")
        if epoch(mark.get("finished_at")) is None or not (
                isinstance(mark.get("machine"), str) and isinstance(mark.get("list"), str) and isinstance(folders, dict)
                and folders and all(isinstance(one, dict) and isinstance(one.get("path"), str) for one in folders.values())):
            return None
        if own and (mark["machine"], {key: one["path"] for key, one in folders.items()}) != (
                own.get("machine"), own.get("folders")):
            return None
    return mark


def dated(seconds):
    return iso(seconds).replace(":", "")


def copies(to, own):
    """The finished copies as (name, mark), the newest first, and the dated names without a usable mark."""
    names = sorted((name for name in os.listdir(to) if DATED.fullmatch(name)), reverse=True)
    found = [(name, read_mark(os.path.join(to, name), own)) for name in names]
    return [one for one in found if one[1]], [name for name, mark in found if not mark]


def partials(to, own):
    """The own copies that grow, that a killed run left, or that go away."""
    return sorted(name for name in os.listdir(to) if name.startswith(PARTIAL)
                  and DATED.fullmatch(name.removeprefix(PARTIAL)) and read_mark(os.path.join(to, name), own))


def count(told):
    """The files and links of each folder of a copy, from its list: {name: {"files", "bytes"}}."""
    found = {path: {"files": 0, "bytes": 0} for path in told if "/" not in path}
    for path, row in told.items():
        if row[0] != "folder":
            one = found[path.partition("/")[0]]
            one["files"] += 1
            one["bytes"] += row[1]
    return found


def read_list(copy, mark):
    """The list of a finished copy and its counts. The mark must tell the same hash and the same counts."""
    with open(os.path.join(copy, LIST), "rb") as file:
        data = file.read()
    if hashlib.sha256(data).hexdigest() != mark["list"]:
        raise Failed(f"{mark['name']}: its list was changed")
    told = json.loads(data)
    counts = count(told)
    if counts != {key: {what: one.get(what) for what in ("files", "bytes")} for key, one in mark["folders"].items()}:
        raise Failed(f"{mark['name']}: the counts in its mark are not those of its list")
    return told, counts


def check_whole(copy, mark):
    """The counts of a finished copy, or Failed when it is not whole any more. The content of the files is not read."""
    told, counts = read_list(copy, mark)
    wrong = sum(1 for _ in differences(told, os.path.join(copy, "data"), content=False))
    if wrong:
        raise Failed(f"{wrong} entries are not as its list tells")
    return counts


def last_counts(to, done):
    """The counts of the newest copy with a usable list, or None."""
    for name, mark in done:
        with suppress(Failed, OSError):
            return read_list(os.path.join(to, name), mark)[1]
    return None


# Rename and remove. Each one calls `check` directly before.

def check_mounts(to):
    """Refuse when something is mounted below the target. Without a list of mounts, the device number must do."""
    try:
        with open(MOUNTS, "rb") as file:
            places = [re.sub(rb"\\([0-7]{3})", lambda code: bytes([int(code[1], 8)]), line.split()[4]) for line in file]
        found = any(place.startswith(os.fsencode(to) + b"/") for place in places)
    except FileNotFoundError:
        device = os.lstat(to).st_dev
        found = any(info.st_dev != device for _, info in tree(to))
    if found:
        raise Failed("something is mounted below the target, so nothing there is renamed or removed")


def check(to, own, name):
    """Only a folder with a valid mark of this target may change, and only when nothing is mounted below the target."""
    check_mounts(to)
    if not read_mark(os.path.join(to, name), own):
        raise Failed(f"{name} has no valid mark of this target, so it stays")


def rename(to, own, name, new):
    check(to, own, name)
    if os.path.lexists(os.path.join(to, new)):
        raise Failed(f"{new} exists already, so {name} keeps its name")
    os.rename(os.path.join(to, name), os.path.join(to, new))


def erase(path, device, at=None):
    """Remove a folder with all in it. It follows no link and stops at another device. The mark of a copy goes last."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
    try:
        if os.fstat(fd).st_dev != device:
            raise Failed("a folder of an old copy is on another disk, so its removal stopped")
        with os.scandir(fd) as entries:
            entries = sorted(entries, key=lambda entry: entry.name == COPY_MARK)
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                erase(entry.name, device, fd)
            else:
                os.unlink(entry.name, dir_fd=fd)
    finally:
        os.close(fd)
    os.rmdir(path, dir_fd=at)


def remove(to, own, name, part=""):
    """Remove an own copy, or a part of one that grows. The next run can finish a removal that was cut."""
    if not name.startswith(PARTIAL):
        rename(to, own, name, PARTIAL + name)
        name = PARTIAL + name
    check(to, own, name)
    erase(os.path.join(to, name, part).rstrip("/"), os.lstat(to).st_dev)


# Run

def enough_space(to, config):
    free = shutil.disk_usage(to).free
    if free < config["freeGB"] * 1e9:
        raise Failed(f"only {gb(free)} are free at the target, and `freeGB` asks for {config['freeGB']:g} GB")


def pull(config, source, into, before):
    """Run rsync one time and give its exit code."""
    remote = f"./{source[2:]}" if source.startswith("~/") else source  # rsync starts in the home folder there.
    command = ["rsync", "-rlpt", "--checksum", "--protect-args", "--chmod=D0700,Fu+r,Fug-s", "--timeout=1800",
               f"--rsh={SSH}", *(f"--exclude={one}" for one in config["exclude"]),
               *([f"--link-dest={before}"] if before else []), "--", f"{config['machine']}:{remote.rstrip('/')}/", f"{into}/"]
    env = {key: value for key, value in os.environ.items() if not key.startswith("RSYNC_")}
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=sys.stderr, env=env)
    except FileNotFoundError:
        raise Failed("rsync is missing on this computer") from None
    try:
        while True:
            try:
                return process.wait(1)
            except subprocess.TimeoutExpired:
                enough_space(into, config)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def make_copy(to, own, config, smaller):
    check_mounts(to)
    enough_space(to, config)
    done, _ = copies(to, own)
    now = time.time()
    if done and (done[0][0] >= dated(now) or epoch(done[0][1]["finished_at"]) > now):
        raise Failed(f"the clock of this computer says {iso(now)}, and the newest copy {done[0][0]} is not older")
    name = dated(now)
    if os.path.lexists(os.path.join(to, name)):
        raise Failed(f"{name} exists already")
    last = last_counts(to, done)
    if done and not last and not smaller:
        raise Failed("the list of no older copy is usable, so the size of the source cannot be compared. If the source is "
                     "right, run `commandr copy run --accept-smaller` one time")
    partial = os.path.join(to, PARTIAL + name)
    data = os.path.join(partial, "data")
    os.mkdir(partial, 0o700)
    mark = {"kind": KIND, "v": 1, "target": own["id"], "machine": own["machine"], "name": name,
            "started_at": iso(now), "finished_at": None}
    write_json(os.path.join(partial, COPY_MARK), mark)
    os.mkdir(data, 0o700)
    for key, source in config["folders"].items():
        into, old = os.path.join(data, key), os.path.join(to, done[0][0], "data") if done else None
        before = os.path.join(old, key) if old and is_folder(old) and is_folder(os.path.join(old, key)) else None
        for left in reversed(range(TRIES)):
            os.mkdir(into, 0o700)
            code = pull(config, source, into, before)
            if code != 24 or not left:
                break
            # Not a second run into it: rsync would change the mode of files that old copies share.
            remove(to, own, PARTIAL + name, os.path.join("data", key))
        if code:
            raise Failed(f"{key}: {CAUSES.get(code, 'rsync failed')} (rsync exit {code})")
        enough_space(to, config)
    told = make_list(data)
    counts = count(told)
    folders = {}
    for key, source in config["folders"].items():
        found = counts[key]
        if not found["files"]:
            raise Failed(f"{key}: the source is empty")
        if last and not smaller and any(found[one] * 2 < last[key][one] for one in found):
            raise Failed(f"{key}: the source has less than half of the last copy: {found['files']} of "
                         f"{last[key]['files']} files, {found['bytes']} of {last[key]['bytes']} bytes. If that is right, "
                         "run `commandr copy run --accept-smaller` one time")
        folders[key] = {"path": source, **found}
    mark.update(folders=folders, list=write_json(os.path.join(partial, LIST), told))
    os.sync()  # The files are on the disk before the name says that they are.
    enough_space(to, config)
    mark["finished_at"] = iso(time.time())
    if mark["finished_at"] < mark["started_at"]:
        raise Failed("the clock of this computer went back during the run")
    check(to, own, PARTIAL + name)
    write_json(os.path.join(partial, COPY_MARK), mark)
    sync_folder(partial)
    rename(to, own, PARTIAL + name, name)
    return name, counts


def total(counts):
    return tuple(sum(one[what] for one in counts.values()) for what in ("files", "bytes"))


def reason(error):
    """The cause as text, and the exit code."""
    if isinstance(error, Stopped):
        return "stopped by a signal", 128 + error.args[0]
    return str(error) if isinstance(error, Failed) else error.strerror or "input or output error", 1


def after_failure(to, own, error, before):
    """Say and store the failure, and remove what this run left. Give the exit code."""
    for sig in SIGNALS:
        signal.signal(sig, signal.SIG_IGN)  # A second signal must not cut the cleaning short.
    text, code = reason(error)
    text = f"no new copy: {text}"

    def store():
        mark, _ = read_own(os.path.join(to, MARK))
        if not mark or mark.get("id") != own["id"]:
            raise Failed("the mark of the target was changed, so the failure is not stored")
        write_json(os.path.join(to, MARK), {**mark, "last_failure": {"at": iso(time.time()), "cause": text}})

    def clean_up():
        for name in partials(to, own):
            remove(to, own, name)

    try:
        new = [name for name, _ in copies(to, own)[0] if name not in before]
        if new:
            text = f"{new[0]} is complete, but a step after it failed: {reason(error)[0]}"
    except OSError:
        pass
    say(text)
    for step in (store, clean_up):
        try:
            step()
        except (OSError, Failed) as second:
            say(f"the end of the failed run: {reason(second)[0]}")
    return code


def run(args):
    os.umask(0o077)
    config = settings()

    def stopped(signum, frame):
        raise Stopped(signum)

    for sig in SIGNALS:
        if signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, stopped)
    try:
        to = target(config, make=True)
        with locked(to, fcntl.LOCK_EX) as held:
            if not held:
                say("another run or a restore uses the target; nothing was done")
                return 1
            own = read_target(to, config, make=True)
            before = [name for name, _ in copies(to, own)[0]]
            try:
                for name in partials(to, own):
                    remove(to, own, name)
                name, counts = make_copy(to, own, config, args.accept_smaller)
                sync_folder(to)
                files, size = total(counts)
                print(f"{name}: {files} files, {gb(size)}")
                for old in before[config["keep"] - 1:]:
                    remove(to, own, old)
                    print(f"{old}: removed, `keep` is {config['keep']}")
                return 0
            except (Failed, OSError, Stopped) as error:
                return after_failure(to, own, error, before)
    except (OSError, Stopped) as error:
        text, code = reason(error)
        say(f"no new copy: {text}")
        return code


# Status

def look():
    """What `status` tells. `state` is good only for a whole copy that is not old. `configured` is None when the settings
    cannot be used."""
    found = {"v": 1, "written_at": iso(time.time()), "configured": None, "state": "unknown", "cause": None, "newest": None, "copies": None,
             "unusable": None, "running": None, "last_failure": None}
    none = {"state": "none", "cause": "no copy was made yet", "copies": 0}
    try:
        config = settings()
        found["configured"] = True
        to = target(config)
        if not to:
            return {**found, **none}
        with locked(to, fcntl.LOCK_SH, wait=0) as held:
            own = read_target(to, config)
            if not own:
                return {**found, **none}
            done, unusable = copies(to, own)
            problem = "its mark is not valid" if unusable else None
            for name, mark in done:
                started, finished = epoch(mark["started_at"]), epoch(mark["finished_at"])
                try:
                    (files, size), wrong = total(check_whole(os.path.join(to, name), mark)), None
                except Failed as error:
                    wrong = str(error)
                except OSError as error:
                    wrong = f"cannot be read ({error.strerror})"
                now = time.time()
                if not started <= finished <= now:
                    wrong = "its times are not in order, or in the future"
                if not wrong:
                    found["newest"] = {
                        "name": name, "started_at": mark["started_at"], "finished_at": mark["finished_at"],
                        "age_seconds": int(now - started), "files": files, "bytes": size}
                    break  # The older ones are only counted.
                unusable.append(name)
                problem = wrong
            cut = partials(to, own) if held else []
            begun = read_mark(os.path.join(to, cut[-1])) if cut else None
        found.update(copies=len(done), unusable=len(unusable), running=not held)
        failure = own.get("last_failure")
        if begun:  # Killed: it could not write its cause.
            found["last_failure"] = {"at": begun.get("started_at"), "cause": "a run ended before it was complete"}
        elif isinstance(failure, dict) and epoch(failure.get("at")) and isinstance(failure.get("cause"), str):
            found["last_failure"] = {"at": failure["at"], "cause": clean(failure["cause"], 400)}
        elif failure is not None:
            found["last_failure"] = {"at": None, "cause": f"it cannot be read in {MARK}"}
        if not found["newest"]:
            found.update(state="none", cause=f"no whole copy: {problem}" if unusable else "no copy was made yet")
        elif found["newest"]["age_seconds"] > OLD:
            found.update(state="old", cause=f"the newest copy is older than {OLD // 3600} hours")
        else:
            found["state"] = "good"
    except BadInput as error:
        found["cause"] = clean(error, 400)
        if isinstance(error, NotSet):
            found["configured"] = False
    except OSError as error:
        found.update(state="unknown", cause=f"the target cannot be read ({error.strerror})")
    return found


def status(args):
    found = look()
    if args.json:
        print(json.dumps(found))
    else:
        newest, failure = found["newest"], found["last_failure"]
        print(f"state:        {found['state']}" + (f" ({found['cause']})" if found["cause"] else ""))
        if newest:
            minutes = newest["age_seconds"] // 60
            print(f"newest copy:  {newest['name']}, {minutes // 60} h {minutes % 60} min old, "
                  f"{newest['files']} files, {gb(newest['bytes'])}")
        if found["copies"] is not None:
            print(f"copies:       {found['copies']}" + (f", {found['unusable']} unusable" if found["unusable"] else ""))
        if found["running"]:
            print("now:          a run uses the target")
        if failure:
            later = newest and failure["at"] and epoch(failure["at"]) >= epoch(newest["started_at"])
            print(f"last failure: {failure['at'] or 'time unknown'}{', after the newest copy' if later else ''}: "
                  f"{failure['cause']}")
    return 0 if found["state"] == "good" else 1


# Restore

def write_tree(source, into):
    """Write each folder, file and link. Times of a folder come last, because writing into it changes them."""
    folders = []
    for path, info in tree(source):
        here, there = os.path.join(source, path), os.path.join(into, path)
        if stat.S_ISDIR(info.st_mode):
            os.mkdir(there, 0o700)
            folders.append((path, info))
        elif stat.S_ISLNK(info.st_mode):
            os.symlink(os.readlink(here), there)
        elif stat.S_ISREG(info.st_mode):
            with open(here, "rb") as old, open(there, "xb") as new:  # Never over a file or through a link.
                shutil.copyfileobj(old, new, 1 << 20)
            os.chmod(there, stat.S_IMODE(info.st_mode))
            os.utime(there, ns=(info.st_atime_ns, info.st_mtime_ns))
    for path, info in reversed(folders):
        os.utime(os.path.join(into, path), ns=(info.st_atime_ns, info.st_mtime_ns))


def restore(args):
    os.umask(0o077)
    path = "/" in args.copy  # A copy can be read without the settings, for example on another computer.
    copy = os.path.realpath(args.copy) if path else os.path.join(os.path.realpath(settings()["to"]), args.copy)
    into, home = os.path.abspath(args.folder), os.path.dirname(copy)
    if os.path.lexists(into) and (not is_folder(into) or os.listdir(into)):
        raise BadInput(f"{clean(into)}: the folder must be empty or new")
    if os.path.commonpath([os.path.realpath(into), home]) == home:
        raise BadInput(f"{clean(into)}: the folder must not be inside the target of the copies")
    missing = BadInput(f"{clean(args.copy)}: " + ("no finished copy is there" if path else (
        f"{home} has no finished copy of its own with this name. `commandr copy status` names the newest. For a copy that "
        "another target made, give the path")))
    if not DATED.fullmatch(os.path.basename(copy)) or not is_folder(copy):
        raise missing
    with locked(home, fcntl.LOCK_SH) as held:
        if not held:
            raise BadInput("a run uses the copies; try again when it ended")
        own = None if path else read_own(os.path.join(home, MARK))[0]
        if not path and not (own and own.get("id")):
            raise BadInput(f"{home}: its mark {MARK} cannot be used; give the path of the copy")
        mark = read_mark(copy, own)
        if not mark:
            raise missing
        told, counts = read_list(copy, mark)
        data, (files, size) = os.path.join(copy, "data"), total(counts)

        def wrong(folder, where):
            paths = sorted(differences(told, folder, content=True))
            for path in paths[:10]:
                say(f"not as in the list: {ascii(path)}")
            if paths:
                say(f"{len(paths)} entries {where} are not as the list of the copy tells")
            return bool(paths)

        damaged = wrong(data, "of the copy itself")
        if not is_folder(into):
            os.mkdir(into, 0o700)
        if shutil.disk_usage(into).free < size:
            raise BadInput(f"{clean(into)}: the copy needs {gb(size)}, and less is free")
        write_tree(data, into)
        if wrong(into, "of the restored folder") or damaged:
            return 1
    print(f"{json.dumps(into, ensure_ascii=False)}: {files} files, {gb(size)}, each one the same as in {mark['name']}")
    for key, one in mark["folders"].items():
        print(f"{clean(key)}: a copy of {json.dumps(one['path'], ensure_ascii=False)} on {clean(mark['machine'])}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="commandr copy", description="Keep dated copies of folders of another machine. "
                                     "The other machine is only read. The settings are `copy` in settings.json.")
    actions = parser.add_subparsers(dest="action", required=True)
    runner = actions.add_parser("run", help="make one copy, then remove the oldest ones above `keep`",
                                epilog="Exit codes: 0 for a new copy, 1 when it or a step after it failed, 2 for a "
                                       "setting or a target that it refuses, 128 plus the signal after a signal.")
    runner.add_argument("--accept-smaller", action="store_true",
                        help="accept a source with less than half of the last copy, this one time")
    shower = actions.add_parser("status", help="show the newest complete copy and the last failure",
                                epilog="Exit codes: 0 only for `good`, else 1.")
    shower.add_argument("--json", action="store_true", help="one JSON object")
    giver = actions.add_parser("restore", help="write a copy into an empty folder and compare each file with the list")
    giver.add_argument("copy", help="the dated name of a copy, or its path")
    giver.add_argument("folder", help="an empty or a new folder on this computer")
    args = parser.parse_args(argv)
    try:
        return {"run": run, "status": status, "restore": restore}[args.action](args)
    except BadInput as error:
        say(error)
        return 2
    except Failed as error:
        say(error)
        return 1
    except OSError as error:
        say(f"{error.strerror or 'input or output error'}"
            + ("; the folder can hold an incomplete restore" if args.action == "restore" else ""))
        return 1


if __name__ == "__main__":
    sys.exit(main())

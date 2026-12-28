#!/usr/bin/env python3
"""Write one JSON file with the agent sessions of this machine and their memory. A timer starts it each minute.

Usage: session_usage.py --out <file> [--clones <folder> ...]
       session_usage.py --print [--clones <folder> ...]

--out     the file to write. Its folder must exist. The file gets the mode 0640 and, from a folder with the setgid bit,
          the group of the folder.
--print   print the JSON and write no file.
--clones  folders that hold the clones of the repositories, for the number of worktrees. A repository in which a
          session works also counts when it is outside these folders. The list can be empty.

It only reads files of /proc, /sys/fs/cgroup and .git folders. It starts no program, opens no network connection, ends
no program, and does not read a command line or an environment. SESSION-USAGE.md beside SKILL.md is the format, with
the definition of a session and what it misses. Linux only.

A value that is not certain is null. When a whole step fails, one line on stderr names the step and the kind of error.

Exit: 0 written, 1 not written (the old file stays, and its time shows its age), 2 wrong arguments.
"""
import argparse
import datetime
import hashlib
import json
import os
import pwd
import re
import stat
import sys
import tempfile
import time

SCHEMA = 1
# The process name (/proc/<pid>/stat) of each agent program. Pi sets its own name; its program file is node.
AGENTS = {"claude", "claude.exe", "codex", "agy", "pi"}
# A process of a container engine is a service, not an agent session: its memory counts in the group of its container.
ENGINE = re.compile(r"/(?:docker|libpod|cri-containerd|crio)-[0-9a-f]{12,}|/(?:docker|kubepods|libpod)(?:[/.]|$)")
GROUP = re.compile(r"(.*/(hc-hold-[A-Za-z0-9_-]+)\.service)(?:/|$)")
# What Git accepts in the file HEAD: the name of a branch or a full hash. Git looks no further than this.
HEAD = re.compile(r"ref:[ \t\r\n]*refs/|[0-9a-fA-F]{40}")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
STAT_KEYS = {"anon": "anon_bytes", "shmem": "shmem_bytes", "kernel": "kernel_bytes",
             "slab_reclaimable": "slab_reclaimable_bytes", "file_dirty": "dirty_bytes",
             "file_writeback": "writeback_bytes"}
GONE = (FileNotFoundError, ProcessLookupError)
ENDED = object()
LIMIT = 64 * 1024  # bytes: far more than Git writes into one of the files that this program reads in a repository
PAUSE = 0.005  # seconds before a second look at a process that is just ending


class Changed(Exception):
    """The processes changed during the reading, so its parts do not fit together."""


def say(step, error):
    print(f"session_usage: not known: {step} ({type(error).__name__})", file=sys.stderr)  # no path and no name


def text(path):
    """A file that the kernel makes, below /proc or /sys/fs/cgroup. For a file of a repository: repository_text()."""
    with open(path, "rb") as handle:
        return os.fsdecode(handle.read())  # keeps each byte, because the text can be a path


def short(*parts):
    return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()[:16]


# --- Processes ------------------------------------------------------------------------------------------------------

def process(proc, pid):
    """(name, parent, start in clock ticks, state) of one process. The name can hold blanks and brackets."""
    raw = text(f"{proc}/{pid}/stat")
    rest = raw[raw.rindex(")") + 2:].split()
    return raw[raw.index("(") + 1:raw.rindex(")")], int(rest[1]), int(rest[19]), rest[0]


def living(proc, pid, began):
    """process() of a process that lives, False when it has ended, None when this is not known."""
    try:
        now = process(proc, pid)
        if now[2] != began:
            return False  # another process has the number now
        # An ended process keeps its entry until its parent collects it. With a second thread the program still runs.
        return now if now[3] not in "ZXx" or len(os.listdir(f"{proc}/{pid}/task")) > 1 else False
    except GONE:
        return False
    except (OSError, ValueError, IndexError):
        return None


def value(proc, pid, began, read):
    """read(proc, pid), ENDED when the process has ended, None when it can live and the value cannot be read."""
    for last in (False, True):
        try:
            got = read(proc, pid)
        except (OSError, ValueError):
            got = None
        now = living(proc, pid, began)  # after the reading: a new process can have taken the number
        if now is False:
            return ENDED
        if now and got is not None:
            return got
        if not last:
            time.sleep(PAUSE)
    return None


def processes(proc):
    """{pid: process()}. The list is not read at one moment, so a process whose parent does not fit is read again."""
    found = {}

    def look(pid):
        try:
            found[pid] = process(proc, pid)
        except GONE:
            found.pop(pid, None)

    for entry in os.listdir(proc):
        if entry.isdigit():
            look(int(entry))
    for _ in range(3):
        lost = [pid for pid, one in found.items() if one[1] and (one[1] not in found or older(found, pid))]
        for pid in lost:
            look(pid)
            if pid in found and found[pid][1]:
                look(found[pid][1])
    if any(one[1] and one[1] not in found for one in found.values()):
        raise Changed
    return found


def older(found, pid):
    """The process started before its parent: the number of the parent was used again, and this is not its child."""
    return found[pid][2] < found[found[pid][1]][2]


def owners(found):
    """{pid: pid of its session}. The session is the outermost agent program above a process, or the process itself."""
    known = {}
    for start in found:
        chain, pid = [], start
        while pid in found and pid not in known and pid not in chain:
            chain.append(pid)
            parent = found[pid][1]
            pid = None if parent in found and older(found, pid) else parent
        owner = known.get(pid)
        for pid in reversed(chain):
            owner = known[pid] = owner or (pid if found[pid][0] in AGENTS else None)
    return {pid: owner for pid, owner in known.items() if owner}


def memory(proc, pid):
    """The bytes in RAM that the kernel cannot drop: anonymous and shared memory, without files and swap. A page that
    several processes use is divided between them, so the sum over the processes counts it once."""
    said = dict(re.findall(r"^(Pss_Anon|Pss_Shmem):\s+(\d+) kB$", text(f"{proc}/{pid}/smaps_rollup"), re.M))
    if len(said) != 2:
        raise ValueError("no memory lines")
    return sum(map(int, said.values())) * 1024


def cgroup(proc, pid):
    return text(f"{proc}/{pid}/cgroup")


def place_of(raw):
    """The cgroup v2 path in the text of a cgroup file, or None: not known, also when it is outside the visible tree."""
    said = re.search(r"^0::(/.*)$", raw or "", re.M)
    return said[1].removesuffix(" (deleted)") if said and not said[1].startswith("/..") else None


def sessions(proc, found, now, uptime, boot, homes):
    """(the sessions, the cgroup paths of their agent groups, the .git folders of their repositories). The folders hold
    None when the repository of a session is not known, and the groups hold None when the group of a session is not."""
    members = {}
    for pid, owner in owners(found).items():
        members.setdefault(owner, []).append(pid)
    out, groups, repositories = [], {}, set()
    for owner, pids in members.items():
        name, _, began, _ = found[owner]
        raw = value(proc, owner, began, cgroup)
        raw = None if raw is ENDED else raw
        if raw and ENGINE.search(raw):
            continue
        place = place_of(raw)
        group = GROUP.match(place or "")
        used, inside = 0, 0 if group else None
        for pid in pids:
            where = value(proc, pid, found[pid][2], cgroup) if group else None
            part = value(proc, pid, found[pid][2], memory)
            if ENDED in (where, part):
                continue
            # One unknown part makes the sum unknown: the rest would look like the whole.
            used = None if None in (used, part) else used + part
            where = place_of(where)
            if where is None:
                inside = None
            elif f"{where}/".startswith(f"{group[1]}/"):
                inside = None if None in (inside, part) else inside + part
        project, used_repository = None, set()
        try:
            repository = repository_of(folder_of(proc, owner))
            if repository:
                used_repository = {repository}
                project = project_of(repository, homes)
        except (OSError, ValueError):
            used_repository = {None}
        last = living(proc, owner, began)
        if last is None or last and last[0] != name:
            raise Changed
        if not last:
            # An agent program below it can be a session of its own now.
            if any(living(proc, pid, found[pid][2]) is not False for pid in pids if pid != owner):
                raise Changed
            continue
        repositories |= used_repository
        in_none = place is not None and "/hc-hold-" not in place
        if group:
            groups[group[1]] = group[2]
        elif not in_none:
            groups[None] = None
        out.append({"id": short(boot, owner, began), "started_at": stamp(now - uptime + began / os.sysconf("SC_CLK_TCK")),
                    "project": project, "memory_bytes": used, "agent_group": group[2] if group else "none" if in_none else None,
                    "group_memory_bytes": inside, "request": None})
    return sorted(out, key=lambda one: (one["started_at"], one["id"])), groups, repositories


# --- Repositories ---------------------------------------------------------------------------------------------------

def repository_text(path):
    """text() of a file that anyone can have put there: a pipe must not stop the program, and a huge file must not fill
    its memory. The checks are on the opened file, because the path can lead to another one a moment later."""
    with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC), "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("no regular file")
        content = handle.read(LIMIT + 1)
    if content is None or len(content) > LIMIT:  # None: a file of the kernel that has nothing to read now
        raise ValueError("no file of Git")
    return os.fsdecode(content)


def kind(path):
    """"folder", "file", "other", or None when it does not exist. Each other error is raised."""
    try:
        mode = os.stat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    return "folder" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else "other"


def absent(path):
    """True only when there is certainly no such entry. Each other error is raised."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    return False


def has_head(place):
    """The folder has a HEAD that Git accepts. An old form of HEAD is a link to the name of a branch."""
    path = os.path.join(place, "HEAD")
    if os.path.islink(path):
        return os.readlink(path).startswith("refs/")
    return kind(path) == "file" and bool(HEAD.match(repository_text(path)))


def common_of(place):
    """The common .git folder of a .git folder, or None when it is no repository: then the search goes on above it, as
    in Git. A worktree has its own HEAD, and the file commondir names the folder that has the rest."""
    link = os.path.join(place, "commondir")
    # With neither of these it is no repository, whatever has the name HEAD there.
    if kind(place) != "folder" or absent(link) and absent(os.path.join(place, "objects")) or not has_head(place):
        return None
    found = kind(link)
    if found == "file":
        named = repository_text(link)
        if not named:
            raise ValueError("an empty commondir")
        place = os.path.join(place, named.rstrip("\r\n"))
    elif found or not absent(link):
        raise ValueError("a worktree without its repository")
    whole = all(kind(os.path.join(place, name)) == "folder" for name in ("objects", "refs"))
    return os.path.realpath(place) if whole else None


def link_of(file):
    """The folder that a .git file names. A relative path starts at the folder of the file."""
    said = re.match(r"gitdir: (.+)", repository_text(file), re.S)
    if not said:
        raise ValueError("a .git file without a path")
    return os.path.join(os.path.dirname(file), said[1].rstrip("\r\n"))


def was_repository(place):
    """For a .git folder that Git does not accept: something shows that worktrees of it can still exist."""
    if kind(place) is None:
        return not absent(place)  # a link to a folder that is gone
    entries = os.path.join(place, "worktrees")
    # The file commondir can name a folder that is gone.
    return not absent(os.path.join(place, "commondir")) or not absent(entries) and bool(os.listdir(entries))


def folder_of(proc, pid):
    """The working folder of a process. An error when it is deleted, or is another folder in the view of this program."""
    link = f"{proc}/{pid}/cwd"
    folder = os.readlink(link)
    if not os.path.samefile(link, folder):
        raise ValueError("another view of the files")
    return folder


def repository_of(folder):
    """The common .git folder of the repository that holds the folder, or None. An error when this is not known.
    As in Git, the search ends where another file system starts."""
    while True:
        place = os.path.join(folder, ".git")
        found = kind(place)
        if found == "other":
            raise ValueError("something else in the place of .git")
        common = common_of(link_of(place) if found == "file" else place)
        if found == "file" and not common:
            raise ValueError("a .git file without a repository")
        common = common or common_of(folder)  # the folder itself: a repository without a checkout
        if common:
            return common
        parent = os.path.dirname(folder)
        if parent == folder or os.stat(parent).st_dev != os.stat(folder).st_dev:
            return None
        folder = parent


def project_of(repository, homes):
    """The folder name of the main checkout, or None. The name of a home folder is the name of a user."""
    folder = os.path.dirname(repository) if os.path.basename(repository) == ".git" else repository
    name = os.path.basename(folder).removesuffix(".git")
    return name if PROJECT.match(name) and folder not in homes else None


def worktrees_of(repository):
    """The number of linked worktrees; the main checkout does not count. None: not known, also when Git would refuse
    the repository or one of its worktrees. A worktree counts when its .git file leads back to its entry here: another
    repository can stand in its old place."""
    folder = os.path.join(repository, "worktrees")
    count = 0
    try:
        if common_of(repository) != repository:
            return None
        if absent(folder):
            return 0
        for entry in os.listdir(folder):
            place = os.path.join(folder, entry)
            try:
                target = repository_text(os.path.join(place, "gitdir")).rstrip(" \t\r\n")
            except OSError:
                if absent(place):
                    continue  # Git removed the entry during the reading
                return None
            # Git writes the path of the .git file of the worktree: absolute, or relative to the entry and out of it.
            if os.path.basename(target) != ".git" or not target.startswith(("/", "../")):
                return None
            file = os.path.join(place, target)
            if absent(os.path.dirname(file)):
                continue  # the folder of the worktree is gone; without only its .git file, Git refuses it
            # The same folder, not the same text: a path can go through a link or another mount.
            if kind(file) != "file" or not os.path.samefile(link_of(file), place) or common_of(place) != repository:
                return None
            count += 1
    except (OSError, ValueError):
        return None
    return count


def worktrees(roots, repositories, homes):
    """[{project, worktrees}] or None: not known. Clones with one name count together. repositories is None when the
    sessions are not known."""
    if repositories is None and not roots:
        return None
    if None in (repositories or ()):
        # It can be one more clone of any project, inside the folders or outside, so each number could be too small.
        say("the repository of a session", ValueError())
        return None
    # Without a folder the list has only what the sessions show, so an empty list would not mean "none".
    doubt = repositories is None or not roots
    found = set(repositories or ())
    try:
        for root in roots:
            for entry in os.listdir(root):
                place = os.path.join(root, entry, ".git")
                try:
                    common = common_of(place)
                    if common or was_repository(place):
                        found.add(common or os.path.realpath(place))
                except (OSError, ValueError):
                    found.add(os.path.realpath(place))  # worktrees_of refuses it too: its number is None
    except (OSError, RecursionError) as error:  # RecursionError: realpath() of a very long chain of links
        say("the folders with clones", error)
        return None
    counts = {}
    for repository in found:
        name = project_of(repository, homes)
        if name:
            number, before = worktrees_of(repository), counts.get(name, 0)
            counts[name] = None if number is None or before is None else before + number
        else:
            doubt = True
    if doubt and not counts:
        return None  # an empty list would say that there is no repository
    return [{"project": name, "worktrees": counts[name]} for name in sorted(counts)]


# --- The agent groups -----------------------------------------------------------------------------------------------

def agent_groups(root, seen):
    """The hc-hold units of herdr-core with their memory; [] means no group, None means not known. seen holds the groups
    that the sessions name, with None for one that is not known, or is None when the sessions are not known."""
    def stop(error):
        if not isinstance(error, GONE):
            raise error

    groups = {place: name for place, name in (seen or {}).items() if place}
    try:
        text(os.path.join(root, "cgroup.controllers"))  # only the root of cgroup v2 has it
        for folder, names, _ in os.walk(root, onerror=stop):
            above = folder[len(root):]
            names[:] = [name for name in names if not ENGINE.search(f"{above}/{name}")]
            for name in names:
                if name.startswith("hc-hold-"):
                    group = GROUP.match(f"{above}/{name}")
                    if not group:
                        raise ValueError("a group with an unknown form of name")
                    groups[group[1]] = group[2]
        if len(set(groups.values())) < len(groups):
            raise ValueError("one ID for two groups")
    except (OSError, ValueError, RecursionError) as error:  # RecursionError: os.walk() of very deep folders
        say("the agent groups", error)
        return None
    if (seen is None or None in seen) and not groups:
        return None
    out = []
    for place, name in sorted(groups.items()):
        folder = root + place  # when it is not there, each value becomes None: a session can name such a group
        one = {"id": name}
        for key, file in (("current_bytes", "memory.current"), ("high_bytes", "memory.high"), ("max_bytes", "memory.max")):
            try:
                value = text(os.path.join(folder, file)).strip()
                one[key] = "max" if value == "max" and key != "current_bytes" else int(value)
            except (OSError, ValueError):
                one[key] = None
        try:
            said = dict(re.findall(r"^(\w+) (\d+)$", text(os.path.join(folder, "memory.stat")), re.M))
        except OSError:
            said = {}
        for key, field in STAT_KEYS.items():
            one[field] = int(said[key]) if key in said else None
        out.append(one)
    return out


# --- The file -------------------------------------------------------------------------------------------------------

def stamp(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def reading(roots, proc="/proc", cgroups="/sys/fs/cgroup"):
    # The time of the start: the values can only be newer. CLOCK_BOOTTIME is the clock of the start times in /proc, also
    # in a container, where /proc/uptime counts from the start of the container.
    now, uptime = time.time(), time.clock_gettime(time.CLOCK_BOOTTIME)
    homes = {os.path.realpath(user.pw_dir) for user in pwd.getpwall()} | {"/"}
    mark = agents = seen = repositories = None
    step = "the boot ID"
    try:
        boot = text(f"{proc}/sys/kernel/random/boot_id").strip()
        if not boot:
            raise ValueError("empty")
        # A container can have the boot ID of the host or one of its own. The start of process 1 changes in both cases.
        # A system that hides the processes of other users hides process 1 too: then the sessions are not known.
        step = "process 1"
        mark = short(boot, "start", process(proc, 1)[2])
        step = "the sessions"
        for last in (False, False, True):
            try:
                agents, seen, repositories = sessions(proc, processes(proc), now, uptime, boot, homes)
                break
            except Changed:
                if last:
                    raise
                time.sleep(PAUSE)
    except (OSError, ValueError, IndexError, Changed) as error:
        say(step, error)
    return {"schema": SCHEMA, "checked_at": stamp(now), "start_mark": mark, "agent_groups": agent_groups(cgroups, seen),
            "sessions": agents, "worktrees": worktrees(roots, repositories, homes), "full_check": None}


def write(path, content):
    """Replace the file in one step, so a reader never sees a half file."""
    handle, temporary = tempfile.mkstemp(prefix=".session-usage-", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(content)
            os.fchmod(file.fileno(), 0o640)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--out")
    target.add_argument("--print", action="store_true")
    parser.add_argument("--clones", nargs="*", default=[])
    args = parser.parse_args()
    content = json.dumps(reading(args.clones), separators=(",", ":")) + "\n"
    if args.print:
        sys.stdout.write(content)
        return 0
    try:
        write(args.out, content)
    except OSError as error:
        print(f"session_usage: the file is not written ({type(error).__name__}, number {error.errno})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

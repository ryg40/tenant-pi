#!/usr/bin/env python3
"""One heavy program at a time on this computer: `commandr heavy run` and `commandr heavy status`.

The lane is an exclusive flock on one file, which scripts/worktree_check.py takes too. A guard process holds the
same lock. When this program is killed, the guard ends the command first, and only then the lock is free.
"""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import select
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "watch"))
from readers import BadInput, in_folder, store  # noqa: E402

KINDS = ("build", "test", "browser", "measure")
DEFAULTS = {"lock": "~/.cache/heavy-jobs/heavy.lock", "limit": 600, "maxLimit": 3600}  # seconds
AT_LIMIT, BAD_INPUT = 124, 2
GRACE = 10  # seconds between SIGTERM and SIGKILL
POLL = 1  # The other programs of this lock look once a second too, so each one has the same chance.
REPORT = 300
SAMPLE = 1  # seconds for the CPU use
ENDING = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
INSIDE = "_COMMANDR_HEAVY_PID"  # in the environment of the command: the process that holds the lane for it
PROC = Path("/proc")


class Ended(Exception):
    """A signal asked this program to end."""


def say(text):
    """Write a message when someone can take it. A closed or full stderr never stops this program."""
    try:
        if select.select([], [sys.stderr], [], 1)[1]:
            os.write(sys.stderr.fileno(), f"commandr heavy: {text}".encode(errors="replace")[:4000] + b"\n")
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def shown(text):
    """Text of another program on one line, with no control or format character."""
    return "".join(" " if unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp", "Cs") else char for char in str(text))


def seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError
    return value


def settings():
    """A broken setting stops the command: with a wrong lock file two heavy programs would run together."""
    root = Path(store())
    path = root / "settings.json"
    try:
        given = json.loads(path.read_text(encoding="utf-8")).get("heavy", {})
        if not isinstance(given, dict) or given.keys() - DEFAULTS.keys():
            raise ValueError
        found = {**DEFAULTS, **given}
        seconds(found["limit"]), seconds(found["maxLimit"])
        lock = Path(found["lock"]).expanduser()
        if not lock.is_absolute() or lock.suffix.lower() == ".holder" or found["limit"] > found["maxLimit"]:
            raise ValueError
    except FileNotFoundError:
        found, lock = DEFAULTS, Path(DEFAULTS["lock"]).expanduser()
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        raise BadInput(f"{path}: cannot use `heavy`. It takes `lock` (an absolute path), `limit` and `maxLimit` "
                       "(seconds, `limit` not above `maxLimit`)") from None
    if lock.is_symlink():  # Replacing the link or its target would split the lane.
        raise BadInput(f"{lock}: the lock file must not be a symbolic link")
    if in_folder(lock, root):  # An empty lock file of another command there would stop that command for ever.
        raise BadInput(f"{lock}: the lock file must lie outside the store")
    return lock, found["limit"], found["maxLimit"]


# The record beside the lock: one line, the form of scripts/worktree_check.py with more fields.

def is_regular(path):
    """Whether this is a regular file, without opening it or following a link; None when nothing is there."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return None


def record_problem(path):
    """Why no record can go to this path, or None. An empty file and an old record can be replaced."""
    regular = is_regular(path)
    if regular is False:
        return f"{path} exists and is not a regular file"
    if regular and path.stat().st_size and not read_record(path):
        return f"{path} exists and is not a record of this lock"
    return None


def write_record(path, kind, command, limit):
    problem = record_problem(path)
    if problem:
        raise BadInput(f"{problem}. Move it away, or set another `lock`")
    folder = os.getcwd()
    pane = os.environ.get("HC_TERMINAL_ID", "")
    line = (f"repository={shlex.quote(os.path.basename(folder) or '/')} folder={shlex.quote(folder)} "
            f"command={shlex.join(command)} pid={os.getpid()} start={datetime.now(timezone.utc).isoformat()} "
            f"limit={limit:g} kind={kind}" + (f" pane={pane}" if pane.isalnum() else ""))
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", errors="replace", delete=False) as temp:
        try:
            temp.write(" ".join(line.splitlines()) + "\n")
            temp.flush()
            os.replace(temp.name, path)
        except BaseException:
            os.unlink(temp.name)
            raise


def read_record(path):
    """The fields of the record, or nothing when this is no record."""
    try:
        if not is_regular(path):
            return {}
        text, = path.read_text(encoding="utf-8").splitlines()
        words = shlex.split(text)  # Each part is quoted, so a name with spaces is one word.
        names = [word[:word.find("=") + 1] for word in words]  # Empty for a word without "=".
        command = names.index("command=")
        pid = len(names) - 1 - names[::-1].index("pid=")  # The last one: the command can have such a word too.
        if names[0] != "repository=" or command > pid or names[pid + 1:pid + 2] != ["start="]:
            return {}
        fields = dict(word.split("=", 1) for word in words[:command] + words[pid:])
        fields.update(text=text, pid=int(fields["pid"]),
                      command=shlex.join([words[command].partition("=")[2], *words[command + 1:pid]]))
        return fields if fields["pid"] > 0 else {}
    except (OSError, ValueError, IndexError):
        return {}


def remove_record(path, pid):
    if read_record(path).get("pid") == pid:
        path.unlink(missing_ok=True)


# Run

def take(path):
    """Wait for the lane and return the open lock file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    record = path.with_suffix(".holder")
    report = 0
    while True:
        lock = path.open("a")
        try:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    holder = read_record(record)
                    if str(holder.get("pid")) == os.environ.get(INSIDE):
                        raise BadInput("this command already runs inside `commandr heavy run`; "
                                       "start it without a second one") from None
                    if time.monotonic() >= report:
                        say(f"waiting; last recorded holder: {shown(holder.get('text', 'not known'))}")
                        report = time.monotonic() + REPORT
                    time.sleep(POLL)
            if path.exists() and os.path.samestat(os.fstat(lock.fileno()), path.stat()):
                return lock
        except BaseException:
            lock.close()
            raise
        lock.close()  # Someone replaced the file, so this lock keeps nobody out.


def only_exited(group):
    """Whether each process of the group has exited and only waits for its parent. In a container whose first process
    collects nothing, such a group stays for ever. Without /proc the answer is no.

    A process whose first thread has ended shows Z too while its other threads run. An exited one counts one thread; 0
    comes only while the system removes it or gives its number to another thread, so the next look decides."""
    exited = []
    for path in PROC.glob("[0-9]*/stat"):
        try:
            fields = path.read_text(errors="replace").rpartition(")")[2].split()
            state, member, threads = fields[0], int(fields[2]), int(fields[17])
        except (OSError, ValueError, IndexError):
            continue  # It ended.
        if member == group:
            exited.append(state in ("Z", "X") and threads == 1)
    return bool(exited) and all(exited)


def end_group(group, child=None):
    """End each process of the group, and say whether all are gone."""
    def gone():
        if child:
            child.poll()  # An exited child counts as a member until someone takes its exit code.
        try:
            os.killpg(group, 0)
            if not only_exited(group):
                return False
            # One look can miss a process that started during it, and so can each later look when every process starts
            # a successor and exits. After SIGKILL none of them can start another, so the second look is certain.
            os.killpg(group, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):  # macOS gives the second one for a group that has only exited.
            return True
        return only_exited(group)

    for sig, wait in ((signal.SIGTERM, GRACE), (signal.SIGKILL, 5)):
        if gone():
            return True
        try:
            os.killpg(group, sig)
        except (ProcessLookupError, PermissionError):
            return True
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if gone():
                return True
            time.sleep(0.02)
    return False


def guard(pipe, lock, record, holder):
    """Wait for the end of the holder. Without its word that all is done, end the command in its place."""
    os.setsid()
    for sig in ENDING:
        signal.signal(sig, signal.SIG_IGN)
    words = b""
    while data := os.read(pipe, 64):
        words += data
    words = words.split()
    if b"done" in words:
        return
    ended = end_group(int(words[0])) if words else True
    remove_record(record, holder)
    lock.close()  # Nobody else holds it now, so the lane is free before the message.
    if words:
        say("the wrapper was killed; " + ("its command was ended" if ended else "a process of its command did not end"))


def hold(lock, record, kind, command, limit, handled, notes):
    """Run the command in the lane, end it at the limit, and leave no process of its group behind.

    Messages go into `notes`: the caller writes them when the lane is free.
    """
    holder = os.getpid()
    pipe, to_guard = os.pipe()
    before = signal.pthread_sigmask(signal.SIG_BLOCK, ENDING)
    guardian = os.fork()
    if not guardian:
        try:
            os.close(to_guard)
            guard(pipe, lock, record, holder)
        finally:
            os._exit(0)  # This also gives back the guard's hold of the lock.
    os.close(pipe)

    def in_child():
        os.write(to_guard, b"%d\n" % os.getpid())  # Before the command starts, so the guard always knows it.
        for sig in handled:
            signal.signal(sig, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_SETMASK, before)

    child = None
    try:
        write_record(record, kind, command, limit)
        try:
            child = subprocess.Popen(command, env={**os.environ, INSIDE: str(holder)}, start_new_session=True,
                                     preexec_fn=in_child)
        except OSError as error:
            notes.append(f"cannot start {command[0]}: {error.strerror}")
            return 127 if isinstance(error, FileNotFoundError) else 126
        signal.pthread_sigmask(signal.SIG_SETMASK, before)
        try:
            code = child.wait(limit)
            return code if code >= 0 else 128 - code
        except subprocess.TimeoutExpired:
            notes.append(f"the limit of {limit:g} seconds was reached; the command was ended")
            return AT_LIMIT
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK, ENDING)  # A second Ctrl-C must not cut this short.
        if child and not end_group(child.pid, child):
            notes.append(f"a process of group {child.pid} did not end; the lane is free all the same")
        try:
            os.write(to_guard, b"done\n")
        except BrokenPipeError:
            pass  # Someone killed the guard.
        os.close(to_guard)
        os.waitpid(guardian, 0)
        remove_record(record, holder)  # Last, because it can fail. The next run replaces a record that stays.


def run(args):
    lock_path, limit, most = settings()
    limit = args.limit or limit
    if limit > most:
        raise BadInput(f"the limit can be at most {most:g} seconds (`maxLimit` in settings.json)")

    def ended(signum, frame):
        raise Ended(signum)

    handled = [sig for sig in ENDING if signal.getsignal(sig) != signal.SIG_IGN]  # nohup stays in force.
    for sig in handled:
        signal.signal(sig, ended)
    notes = []
    try:
        with take(lock_path) as lock:
            return hold(lock, lock_path.with_suffix(".holder"), args.kind, args.command, limit, handled, notes)
    except Ended as signum:
        return 128 + signum.args[0]
    finally:
        for note in notes:
            say(note)


# Status

def processes():
    """Parent, CPU ticks and start of each process; empty without /proc."""
    found = {}
    for folder in PROC.glob("[0-9]*"):
        try:
            words = (folder / "stat").read_text(errors="replace").rpartition(")")[2].split()
            found[int(folder.name)] = int(words[1]), int(words[11]) + int(words[12]), int(words[19])
        except (OSError, ValueError, IndexError):
            pass  # It ended.
    return found


def users(path):
    """The processes that hold the lock, and the others that have its file open."""
    file, holders, waiting = path.stat(), set(), set()
    for folder in PROC.glob("[0-9]*"):
        try:
            for fd in os.listdir(folder / "fd"):
                try:
                    if not os.path.samestat(os.stat(folder / "fd" / fd), file):
                        continue
                    held = "\nlock:" in (folder / "fdinfo" / fd).read_text()
                except OSError:
                    continue
                (holders if held else waiting).add(int(folder.name))
        except OSError:
            pass  # It ended, or it belongs to another user.
    return holders, waiting - holders


def is_free(path):
    # A shared lock for a moment. The programs of this lane try again, and two looks do not disturb each other.
    with path.open() as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False


def cpu(holders):
    """CPU use of the holders and all processes below them, in percent of one core."""
    def tree(table):
        found, todo = set(holders), list(holders)
        while todo:
            parent = todo.pop()
            new = {pid for pid, (above, _, _) in table.items() if above == parent} - found
            found |= new
            todo += new
        return {pid: table[pid][1] for pid in found if pid in table}

    begin, before = time.monotonic(), tree(processes())
    time.sleep(SAMPLE)
    after = tree(processes())
    if not before or not after:
        return "unknown"
    ticks = sum(count - before.get(pid, 0) for pid, count in after.items())
    share = ticks / os.sysconf("SC_CLK_TCK") / (time.monotonic() - begin) * 100
    return f"{share:.0f}% of one core, by its processes that were alive during the sample"


def span(value):
    minutes, rest = divmod(max(0, int(value)), 60)
    return f"{minutes} min {rest} s"


def process_text(pid, name):
    """The folder, the command or the pane of a process, or None."""
    try:
        if name == "cwd":
            return os.readlink(PROC / str(pid) / "cwd")
        words = (PROC / str(pid) / name).read_bytes().decode(errors="replace").split("\0")
    except OSError:
        return None
    if name == "cmdline":
        return shlex.join(words[:-1]) or None
    return next((word.partition("=")[2] for word in words if word.startswith("HC_TERMINAL_ID=")), None)


def held_time(record):
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(record["start"])).total_seconds()
    except (KeyError, ValueError, TypeError):
        return None


def age(pid, table):
    """Seconds since the start of the process, or None."""
    if pid not in table:
        return None
    # The start counts from the boot of the kernel. In a container, /proc/uptime can count from the start of the container.
    return time.clock_gettime(time.CLOCK_BOOTTIME) - table[pid][2] / os.sysconf("SC_CLK_TCK")


def status(args):
    path = settings()[0]
    record = {}
    print(f"lock:    {path}")
    if not path.exists():
        print("holder:  none\nwaiting: 0")
        return 0
    linux = (PROC / "self/fdinfo").is_dir()
    holders, waiting, table = set(), set(), {}
    for _ in range(3):  # A program can take or free the lane during the look.
        holders, waiting = users(path) if linux else (set(), set())
        record, table = read_record(path.with_suffix(".holder")), processes()
        if holders:
            break
        if is_free(path):
            print("holder:  none")
            print(f"waiting: {count(waiting, table) if linux else 'unknown'}")
            return 0
    pid = record.get("pid")
    if holders and pid not in holders:
        # The record is from another run, or the program that took the lane writes none.
        record = {}
        pid = min((one for one in holders if table.get(one, (0,))[0] not in holders), default=min(holders))
    elif not holders and pid:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            record, pid = {}, None
        except PermissionError:
            pass
    held = held_time(record)
    if linux and record and (held is None or (age(pid, table) or 0) < held - 1):  # One second for rounding.
        # The process is younger than the record: another one had this number then.
        record, held = {"limit": "unknown"}, None
        pid = pid if holders else None
    if not pid:
        print("holder:  unknown process, no limit known")
    else:
        print(f"holder:  process {pid}" + (f" ({shown(record['kind'])})" if "kind" in record else "")
              + ("" if holders else ", as recorded beside the lock"))
        if held is not None:
            print(f"held:    {span(held)}")
        elif pid in table:
            print(f"held:    unknown; the process is {span(age(pid, table))} old")
        else:
            print("held:    unknown")
        try:
            print(f"limit:   {span(float(record['limit']))}")
        except KeyError:
            print("limit:   no limit")
        except (ValueError, OverflowError):
            print("limit:   unknown")
        print(f"folder:  {shown(process_text(pid, 'cwd') or record.get('folder') or 'unknown')}")
        print(f"command: {shown(record.get('command') or process_text(pid, 'cmdline') or 'unknown')}")
        print(f"pane:    {shown(process_text(pid, 'environ') or record.get('pane') or 'unknown')}")
        print(f"cpu:     {cpu(holders or {pid})}")
    print(f"waiting: {count(waiting, table) if linux else 'unknown'}")
    return 0


def count(waiting, table):
    """The programs that have the lock file open. A shell and the flock that it started are one."""
    number = sum(table.get(pid, (0,))[0] not in waiting for pid in waiting)
    return f"{number} (programs that have the lock file open)"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="commandr heavy",
                                     description="Run one heavy program at a time on this computer.")
    actions = parser.add_subparsers(dest="action", required=True)
    runner = actions.add_parser("run", help="wait for the lane, run the command, end it at its limit",
                                usage="commandr heavy run [--limit SECONDS] <kind> -- <command...>",
                                epilog="Exit codes: that of the command; 124 at the limit; 2 for bad input; 126 or 127 "
                                       "when the command cannot start; 128 plus the signal after a signal.")
    runner.add_argument("--limit", type=float, metavar="SECONDS", help="less, or more up to `maxLimit`")
    runner.add_argument("kind", choices=KINDS, help="what the command does; `status` shows it")
    actions.add_parser("status", help="show the holder and the number that waits; it stops nothing")
    argv = list(sys.argv[1:] if argv is None else argv)
    end = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:end])
    try:
        if args.action == "status":
            return status(args)
        args.command = argv[end + 1:]
        if not args.command:
            runner.error("write `--` and then the command")
        if args.limit is not None:
            try:
                seconds(args.limit)
            except ValueError:
                runner.error("--limit takes a number of seconds above 0")
        return run(args)
    except BadInput as error:
        say(error)
        return BAD_INPUT
    except OSError as error:
        say(error)
        return 1


if __name__ == "__main__":
    sys.exit(main())

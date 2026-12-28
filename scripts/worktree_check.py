#!/usr/bin/env python3
"""Run the full offline check in a worktree, borrowing dependencies from the main checkout."""
import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
if __package__:
    from . import check
else:
    import check
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages/commandr/heavy"))
from heavy import read_record, record_problem, shown  # The rule for the record beside the lock.


def last_holder(holder):
    record = read_record(holder)
    if not record:
        return "not known"
    details = shown(record["text"])
    try:
        os.kill(record["pid"], 0)
    except ProcessLookupError:
        return (f"{details} (process not running; another process still holds the lock, "
                "possibly the child check of a killed run)")
    except (OverflowError, OSError):
        pass  # A permission error says nothing about the process.
    return details


@contextmanager
def heavy_lock(path, command, timeout, limit=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    holder = path.with_suffix(".holder")
    if path.is_symlink():
        raise ValueError(f"{path}: the lock file must not be a symbolic link")
    lock = path.open("a")
    try:
        deadline = time.monotonic() + timeout
        report = 0
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if path.exists() and os.path.samestat(os.fstat(lock.fileno()), path.stat()):
                    break
                lock.close()  # Someone replaced the file, so this lock keeps nobody out.
                lock = path.open("a")
            except BlockingIOError:
                outer = os.environ.get("_COMMANDR_HEAVY_PID")
                if outer and str(read_record(holder).get("pid")) == outer:
                    raise ValueError("`commandr heavy run` holds the lock for this check, and the check takes it "
                                     "by itself; start it without `commandr heavy`") from None
                now = time.monotonic()
                if now >= report:
                    print(f"last recorded holder: {last_holder(holder)}", file=sys.stderr, flush=True)
                    report = now + 300
                if now >= deadline:
                    raise TimeoutError(f"timed out waiting for {path}") from None
                time.sleep(min(1, deadline - now))
        record = (f"repository=tenant-pi command={shlex.join(command)} pid={os.getpid()} "
                  f"start={datetime.now(timezone.utc).isoformat()}" + (f" limit={limit}" if limit else ""))
        record = " ".join(record.splitlines()) + "\n"  # One line, also with a line break in an argument.
        written = False
        try:
            problem = record_problem(holder)
            if problem:  # The lock alone keeps the others out, so the check goes on.
                print(f"{problem}. This run writes no record", file=sys.stderr, flush=True)
            else:
                with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as temp:
                    try:
                        temp.write(record)
                        temp.flush()
                        written = True
                        os.replace(temp.name, holder)
                    except BaseException:
                        Path(temp.name).unlink(missing_ok=True)
                        raise
            yield lock.fileno()
        finally:
            try:
                if written and stat.S_ISREG(holder.lstat().st_mode) and holder.read_text(encoding="utf-8") == record:
                    holder.unlink()
            except (OSError, UnicodeError):
                pass  # Not ours.
    finally:
        lock.close()


HIGH_LOAD = 8
AT_LIMIT = 124  # also of timeout(1) and `commandr heavy`; check.py ends with 0 or 1


class HoldLimit(SystemExit):
    """The time of this check in the lock is over."""


def wait_for_load(timeout):
    """Wait for a low load, and return the part of the time that is left; 0 means: start at any load."""
    deadline = time.monotonic() + timeout
    while (load := os.getloadavg()[0]) >= HIGH_LOAD:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(f"The wait for a lower load is over; one-minute load {load}", file=sys.stderr, flush=True)
            return 0
        time.sleep(min(10, remaining))
    return max(0, deadline - time.monotonic())


@contextmanager
def quiet_lock(path, command, lock_timeout, load_timeout, limit):
    """Take the lock at a low load. The wait for the load never holds the lock, so it blocks no other program."""
    while True:
        load_timeout = wait_for_load(load_timeout)
        begin = time.monotonic()
        with heavy_lock(path, command, lock_timeout, limit) as lock_fd:
            if not load_timeout or os.getloadavg()[0] < HIGH_LOAD:
                yield lock_fd
                return
        # The load rose during the wait for the lock, for example from the program before.
        lock_timeout = max(0, lock_timeout - (time.monotonic() - begin))
        print("The load is high again; the lock is given back", file=sys.stderr, flush=True)
        pause = min(10, load_timeout)
        time.sleep(pause)
        load_timeout -= pause


@contextmanager
def hold_limit(seconds):
    """End the work inside after this time. The signal takes the way of Ctrl-C, so each cleanup runs."""
    def over(signum, frame):
        signal.pthread_sigmask(signal.SIG_BLOCK, DEFERRED)  # A second signal must not cut the cleanup short.
        raise HoldLimit(AT_LIMIT)

    mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    previous = signal.signal(signal.SIGALRM, over)
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, (signal.SIGALRM,))  # Blocked by the caller, one can wait already.
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, signal.SIG_IGN)  # Drops one that waits: the work is over.
        signal.signal(signal.SIGALRM, previous)
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def installed_matches(modules, expected):
    """npm can omit optional platform packages. It must not substitute other versions."""
    try:
        actual = json.loads((modules / ".package-lock.json").read_bytes())["packages"]
        for name, entry in actual.items():
            if any(entry.get(field) != expected[name].get(field) for field in ("version", "integrity")):
                return False
            if json.loads((modules.parent / name / "package.json").read_bytes())["version"] != entry["version"]:
                return False
        return all(expected[name].get("optional") for name in expected.keys() - actual.keys())
    except (OSError, ValueError, KeyError):
        return False


def dependencies(root, main):
    """Compare every lock before choosing a source for a missing test dependency tree."""
    locks = {}
    for name in check.git(root, "ls-files", "-z", "--", "packages/*/package-lock.json").split("\0"):
        if not name:
            continue
        folder = Path(name).parent
        if (root / folder).resolve() != root / folder or (main / folder).resolve() != main / folder:
            raise ValueError(f"linked package folder: {folder}")
        data = (root / name).read_bytes()
        if data != (main / name).read_bytes():
            raise ValueError(f"{name} differs from the main checkout at {main}")
        scripts = json.loads((root / folder / "package.json").read_bytes()).get("scripts", {})
        if any(script in scripts for script, _ in check.NPM_SUITES):
            entries = json.loads(data)["packages"]
            entries.pop("", None)
            if entries:
                locks[folder] = entries

    for folder, entries in locks.items():
        dest = root / folder / "node_modules"
        if os.path.lexists(dest):
            continue
        # Some packages share the same locked tree. A sibling can supply it if this install is stale.
        candidates = [folder] + [other for other in locks if other != folder and locks[other] == entries]
        for candidate in candidates:
            source = main / candidate / "node_modules"
            if installed_matches(source, entries):
                yield source, dest
                break
        else:
            raise ValueError(f"no installed dependencies match {folder}/package-lock.json in {main}")


TEMP_PARENT = Path("/var/tmp").resolve()
INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
DEFERRED = (*INTERRUPTS, signal.SIGALRM)  # SIGALRM: hold_limit


@contextmanager
def defer_interrupts():
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, DEFERRED)
    try:
        yield previous
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


@contextmanager
def defer_after():
    """Hold the signals back from the end of this block on, so none cuts the unwind around it between two steps."""
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK, DEFERRED)


def rename_exclusive(moved, path):
    # Plain rename can overwrite an existing empty directory.
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(moved), os.fsencode(path)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(src, dst, 0x4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError("exclusive rename unavailable")
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), os.fspath(path))


@defer_interrupts()
def remove_created(path, identity):
    private = Path(tempfile.mkdtemp(dir=path.parent, prefix=".wt-cleanup-"))
    moved = private / path.name
    try:
        try:
            path.rename(moved)
        except FileNotFoundError:
            return
        if not os.path.samestat(identity, moved.lstat()):
            try:
                rename_exclusive(moved, path)
            except OSError as error:
                raise OSError(f"keeping replacement for {path} at {moved}: {error}") from error
            raise OSError(f"keeping replaced directory: {path}")
        shutil.rmtree(moved)
    finally:
        if not os.path.lexists(moved):
            private.rmdir()


@defer_interrupts()
def remove_stage(staged):
    try:
        staged.rmdir()  # An open failure can also prevent rmtree from opening an empty directory.
    except FileNotFoundError:
        pass  # Already published.
    except OSError:
        shutil.rmtree(staged)
    staged.parent.rmdir()


def new_directory(cleanup, dest=None, source=None):
    if dest is None:
        # A general random suffix can contain "eyJ", which the footer redacts in test paths.
        dest = TEMP_PARENT / f"wt-{secrets.token_hex(5)}"
    stage = dest.parent / f".wt-stage-{secrets.token_hex(16)}"
    staged = stage / dest.name
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    with ExitStack() as staging, defer_after():
        with defer_interrupts():
            stage.mkdir(mode=0o700)
            staging.callback(remove_stage, staged)
            staged.mkdir(mode=0o700)
            # Pin our inode before anyone can replace the published directory.
            fd = os.open(staged, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            cleanup.callback(os.close, fd)
            identity = os.fstat(fd)
        if source is not None:
            shutil.copytree(source, staged, symlinks=True, dirs_exist_ok=True)
            check_links(source, staged)
        with defer_interrupts():
            rename_exclusive(staged, dest)
            cleanup.callback(remove_created, dest, identity)
    signal.pthread_sigmask(signal.SIG_SETMASK, mask)
    return dest


def links_in(folder):
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_symlink():
                yield Path(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                yield from links_in(entry.path)


def check_links(source, dest):
    """A link must reach its original target or the copy of that target."""
    source = source.resolve(strict=True)
    for link in links_in(dest):
        original = source / link.relative_to(dest)
        try:
            target = original.resolve(strict=True)
            if link.samefile(target):
                continue
            if target.is_relative_to(source) and link.samefile(dest / target.relative_to(source)):
                continue
        except (OSError, RuntimeError) as error:
            raise ValueError(f"cannot resolve copied link {link} from {original}: {error}") from error
        raise ValueError(f"copied link {link} has a different target than {original}")


def run_check(root, home, jobs, lock_fd):
    main = (root / check.git(root, "rev-parse", "--git-common-dir")).resolve().parent
    if any(TEMP_PARENT.is_relative_to(path) for path in (home, root, main)):
        raise ValueError("/var/tmp must be outside the home and both checkouts")
    with ExitStack() as cleanup, defer_after():
        for source, dest in dependencies(root, main):
            new_directory(cleanup, dest, source)
            # Relative links that leave the copy can change target at the final depth.
            check_links(source, dest)
        env = dict(os.environ, HOME=str(new_directory(cleanup)), TMPDIR=str(new_directory(cleanup)),
                   PYTHONDONTWRITEBYTECODE="1")
        command = [sys.executable, "-B", "scripts/check.py", "--all", "--jobs", str(jobs)]
        # If SIGKILL stops this wrapper, the check still holds the lock until it exits.
        child = None
        try:
            with defer_interrupts() as mask:  # A signal waits until the check is known here and can be stopped.
                child = subprocess.Popen(command, cwd=root, env=env, start_new_session=True, pass_fds=(lock_fd,),
                                         preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, mask))
            code = child.wait()
            signal.setitimer(signal.ITIMER_REAL, 0)  # The result is here; a late limit must not replace it.
        except BaseException:
            # Stop the suites too, before removing the directories they use.
            if child:
                # Each suite has a session of its own, which only the check can end: give it the time for that.
                check.end_group(child, check.STOP_GRACE + 3)
            raise
        return code if code >= 0 else 128 - code


def main(argv=None, root=check.ROOT):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "After SIGKILL, the child keeps the lock until it exits. Take and hold "
        "$HOME/.cache/heavy-jobs/heavy.lock before cleanup. Inspect packages/*/node_modules "
        "and the two /var/tmp/wt-* directories. Check for leftover directories named "
        ".wt-stage-* or .wt-cleanup-* under packages/*/ and /var/tmp/. Remove only this run's copies, "
        "temporary directories and stale heavy.holder beside the lock. Keep replacements, "
        "uncertain paths, existing installs and heavy.lock."))
    parser.add_argument("--jobs", type=check.positive, default=3, help="parallel checks (default: 3)")
    parser.add_argument("--lock-timeout", type=int, default=1800, metavar="SECONDS",
                        help="stop if the shared lock is still busy (default: 1800)")
    parser.add_argument("--load-timeout", type=int, default=1200, metavar="SECONDS",
                        help=("start even at a load of 8 or more after this wait, "
                                                             "which is without the lock (default: 1200)"))
    parser.add_argument("--limit", type=check.positive, default=1800, metavar="SECONDS",
                        help="end the check after this time in the lock, with exit code 124 (default: 1800)")
    parser.add_argument("--stamp-status", action="store_true",
                        help="only show the local and the remote stamp of this tree, as scripts/check.py does")
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    if args.stamp_status:
        return check.main(["--stamp-status"], root)
    if min(args.lock_timeout, args.load_timeout) < 0:
        parser.error("timeouts must be nonnegative")
    home = Path.home().resolve()
    lock = home / ".cache/heavy-jobs/heavy.lock"
    try:
        command = ["python3", "-B", "scripts/worktree_check.py", *argv]
        with quiet_lock(lock, command, args.lock_timeout, args.load_timeout, args.limit) as lock_fd:
            with hold_limit(args.limit):
                return run_check(root, home, args.jobs, lock_fd)
    except HoldLimit:
        print(f"worktree_check: STOPPED at the limit of {args.limit} seconds in the lock. This is not a failed check. "
              "Run it again, or give more time with --limit", file=sys.stderr, flush=True)
        return AT_LIMIT
    except (OSError, ValueError, KeyError) as error:
        print(f"worktree_check: {error}", file=sys.stderr)
        return 1


def interrupt(signum, frame):
    signal.pthread_sigmask(signal.SIG_BLOCK, DEFERRED)  # As in hold_limit.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    for sig in INTERRUPTS:
        signal.signal(sig, interrupt)
    sys.exit(main())

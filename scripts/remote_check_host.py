"""The part of remote_check.py that runs on the other machine. remote_check.py sends this text over ssh.

Standard input: one JSON line, the Git bundle, then a line every few seconds for as long as the caller lives.
The last line of the output is the token of the run and the result. Without that line there is no result.
"""
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

MIN_AVAILABLE_MB = 4096
SILENCE = 60  # seconds without a sign of the caller
PR_SET_CHILD_SUBREAPER = 36
MARK = "REMOTE_CHECK_RUN"  # in the environment of each process of a check; the value is the folder of the run


def interrupt(signum, frame):
    raise SystemExit(128 + signum)


def git(folder, *args):
    return subprocess.run(("git", "-C", str(folder), *args), check=True, text=True, stdout=subprocess.PIPE,
                          stdin=subprocess.DEVNULL).stdout.strip()


def available_mb():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


def wait_for(done):
    """Wait until done() is true, and stop waiting when the caller is gone."""
    heard = time.monotonic()
    while not done():
        if select.select([0], [], [], 1)[0]:
            if not os.read(0, 4096):
                raise SystemExit("remote_check: the connection ended; the check stops")
            heard = time.monotonic()
        elif time.monotonic() - heard > SILENCE:
            raise SystemExit("remote_check: no sign of the caller; the check stops")


def reap_orphans(child):
    """A test can wait until a process without a parent is gone, so take its exit at once, as init does."""
    def reap(signum, frame):
        try:
            while (ended := os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)) and ended.si_pid != child.pid:
                os.waitpid(ended.si_pid, 0)
        except ChildProcessError:
            pass

    signal.signal(signal.SIGCHLD, reap)


def locked(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def ended_leftovers(folder):
    """Kill each process with the mark of an earlier run, and say whether there was none.

    A run that was killed left its folder here, and the mark is the whole path of that folder.
    A file or a link is no run."""
    marks = {f"{MARK}={run}".encode() for run in folder.iterdir()
             if re.fullmatch("[0-9a-f]{16}", run.name) and stat.S_ISDIR(run.lstat().st_mode)}
    none = True
    for process in Path("/proc").glob("[0-9]*"):
        try:
            handle = os.pidfd_open(int(process.name))  # First, so the signal cannot reach a later process of this number.
        except OSError:
            continue  # It ended.
        try:
            if not marks.isdisjoint((process / "environ").read_bytes().split(b"\0")):
                none = False
                signal.pidfd_send_signal(handle, signal.SIGKILL)
        except OSError:
            pass  # It ended, or it belongs to another user.
        finally:
            os.close(handle)
    return none


def stop(child):
    """End the check and each process that it left. A process that lost its parent belongs to this one."""
    child.terminate()  # worktree_check.py then removes its copies and its temporary folders.
    try:
        child.wait(30)
    except subprocess.TimeoutExpired:
        pass
    while True:
        for pid in Path(f"/proc/self/task/{os.getpid()}/children").read_text().split():
            os.kill(int(pid), signal.SIGKILL)
        try:
            os.waitpid(-1, 0)
        except ChildProcessError:
            return


def receive(source, size, bundle):
    while size:
        data = source.read(min(size, 1 << 20))
        if not data:
            raise SystemExit("remote_check: the connection ended before the commit was here")
        bundle.write(data)
        size -= len(data)
    bundle.flush()


def prepare(clone, run, job, bundle):
    """Make a repository of this run alone, so its stamp is its own, and return it with a worktree of the commit."""
    main, work = run / "main", run / "work"
    git(run, "init", "-q", str(main))
    if job["shallow"]:
        # A bundle does not name the boundary of a shallow clone, and without it Git refuses the bundle.
        (main / ".git/shallow").write_text("".join(f"{commit}\n" for commit in job["shallow"]))
    git(main, "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "-q", bundle, "HEAD")
    git(main, "checkout", "-q", "--detach", job["commit"])
    git(main, "worktree", "add", "-q", "--detach", str(work), job["commit"])
    for name in git(main, "ls-files", "packages/*/package-lock.json").splitlines():
        modules = (clone / name).with_name("node_modules")
        if modules.is_dir():
            (main / name).with_name("node_modules").symlink_to(modules)  # worktree_check.py copies from here.
    return main, work


def check(clone, folder, job, bundle):
    """Run the check and return its result. Without proof that it is the result of this commit there is none."""
    run = folder / secrets.token_hex(8)
    run.mkdir(mode=0o700)  # It holds the whole history, also after a crash.
    try:
        main, work = prepare(clone, run, job, bundle)
        # The caller gives up long before this wait for the lock of heavy jobs ends: no result, not a failed check.
        child = subprocess.Popen((sys.executable, "-B", "scripts/worktree_check.py",
                                  "--lock-timeout", str(job["timeout"] + 600)), cwd=work, stdin=subprocess.DEVNULL,
                                 stderr=subprocess.STDOUT, env=dict(os.environ, **{MARK: str(run)}))
        try:
            reap_orphans(child)
            wait_for(lambda: child.poll() is not None)
        finally:
            for name in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                signal.signal(name, signal.SIG_IGN)
            signal.signal(signal.SIGCHLD, signal.SIG_DFL)
            code = child.returncode
            stop(child)
        result = {"exit": code, "commit": git(work, "rev-parse", "HEAD"), "tree": git(work, "rev-parse", "HEAD^{tree}"),
                  "clean": not git(work, "status", "--porcelain", "--untracked-files=all"), "stamp": None}
        if (result["commit"], result["tree"], result["clean"]) != (job["commit"], job["tree"], True):
            raise SystemExit("remote_check: the worktree is no longer the commit; the result does not count")
        if code == 0:
            try:
                result["stamp"] = json.loads((main / ".git/check-stamps" / job["tree"]).read_text())
            except (OSError, ValueError):
                raise SystemExit("remote_check: this run wrote no stamp; the result does not count") from None
        return result
    finally:
        shutil.rmtree(run, ignore_errors=True)


def main():
    for name in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(name, interrupt)
    if ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0):
        raise SystemExit("remote_check: this machine cannot keep hold of the processes of a check")
    source = open(0, "rb", buffering=0, closefd=False)
    job = json.loads(source.readline())
    folder = Path.home() / ".cache/remote-check"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir="/var/tmp") as bundle, (folder / "lock").open("a") as lock:
        receive(source, job["size"], bundle)
        if not locked(lock):
            print("remote_check: another remote check runs there; this one waits for its end", flush=True)
            wait_for(lambda: locked(lock))
        # Only one run holds this lock, so each process with a mark is left from a run that was killed.
        wait_for(lambda: ended_leftovers(folder))
        if available_mb() < MIN_AVAILABLE_MB:
            raise SystemExit(f"remote_check: refused, only {available_mb()} MB of memory available there, "
                             f"{MIN_AVAILABLE_MB} needed")
        result = check(Path.home() / "tenant-pi", folder, job, bundle.name)
    print(job["token"] + json.dumps(result), flush=True)


main()

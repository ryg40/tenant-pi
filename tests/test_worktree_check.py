"""Offline worktree checks with a scratch home, lock and main checkout."""
from contextlib import ExitStack, redirect_stderr
import fcntl
import io
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import worktree_check as worktree


class WorktreeCheckTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = base / "home"
        self.main = base / "main"
        self.root = base / "worktree"
        self.home.mkdir()
        self.main.mkdir()
        (self.root / "scripts").mkdir(parents=True)
        self.child = self.root / "scripts/check.py"
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.load = self.enterContext(patch.object(os, "getloadavg", return_value=(0, 0, 0)))
        self.locks = []
        self.enterContext(patch.object(worktree.check, "git", side_effect=self.git))

    def git(self, root, command, *args):
        if command == "rev-parse":
            return str(self.main / ".git")
        self.assertEqual(command, "ls-files")
        return "\0".join(self.locks)

    def package(self, name):
        folder = Path("packages") / name
        self.locks.append(str(folder / "package-lock.json"))
        lock = json.dumps({"packages": {"node_modules/sample": {"version": "1.0.0"}}})
        for tree in (self.main, self.root):
            (tree / folder).mkdir(parents=True)
            (tree / folder / "package-lock.json").write_text(lock)
            (tree / folder / "package.json").write_text('{"scripts":{"test":"true"}}')
        modules = self.main / folder / "node_modules"
        (modules / "sample").mkdir(parents=True)
        (modules / ".package-lock.json").write_text(lock)
        (modules / "sample/package.json").write_text('{"version":"1.0.0"}')
        return self.root / folder / "node_modules"

    def test_failed_check_removes_only_its_copies(self):
        original = self.package("installed")
        marker = original / "sample/package.json"
        marker.parent.mkdir(parents=True)
        marker.write_text("original")
        copy = self.package("missing")
        self.child.write_text(f"""from pathlib import Path
if not Path({str(copy)!r}, "sample/package.json").is_file():
    raise SystemExit(8)
if Path({str(marker)!r}).read_text() != "original":
    raise SystemExit(9)
raise SystemExit(7)
""")
        self.assertEqual(worktree.main([], self.root), 7)
        self.assertEqual(marker.read_text(), "original")
        self.assertFalse(os.path.lexists(copy))

    def test_install_during_copy_survives(self):
        dest = self.package("missing")
        marker = dest / "keep"
        self.child.write_text('from pathlib import Path\nPath("ran").touch()')
        copytree = shutil.copytree

        def install(*args, **kwargs):
            if not marker.exists():
                dest.mkdir(exist_ok=True)
                marker.write_text("original")
            return copytree(*args, **kwargs)

        with patch.object(shutil, "copytree", install), redirect_stderr(io.StringIO()):
            self.assertNotEqual(worktree.main([], self.root), 0)
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual(list(dest.iterdir()), [marker])
        self.assertEqual(marker.read_text(), "original")
        self.assertFalse(list(dest.parent.glob(".wt-stage-*")))

    def test_second_run_waits_and_reports_first_holder(self):
        path = self.home / "lock"
        error = io.StringIO()
        with ExitStack() as first, redirect_stderr(error):
            first.enter_context(worktree.heavy_lock(path, ["first-job"], 10))

            def release(_seconds):
                self.assertIn("repository=tenant-pi", error.getvalue())
                self.assertIn("command=first-job", error.getvalue())
                self.assertIn(f"pid={os.getpid()}", error.getvalue())
                self.assertIn("start=", error.getvalue())
                first.close()

            with patch.object(worktree.time, "sleep", side_effect=release) as wait:
                with worktree.heavy_lock(path, ["second-job"], 10):
                    wait.assert_called()

    def test_the_record_of_another_program_survives(self):
        path = self.home / "lock"
        with worktree.heavy_lock(path, ["job"], 10):
            path.with_suffix(".holder").write_text("of another program")
        self.assertEqual(path.with_suffix(".holder").read_text(), "of another program")

    def test_a_foreign_file_in_place_of_the_record_stays_and_stops_no_check(self):
        path = self.home / "lock"
        holder = path.with_suffix(".holder")
        holder.write_text("notes of someone")
        with redirect_stderr(io.StringIO()) as error:
            with worktree.heavy_lock(path, ["job"], 10):
                self.assertEqual(holder.read_text(), "notes of someone")
        self.assertIn(str(holder), error.getvalue())
        self.assertEqual(holder.read_text(), "notes of someone")
        holder.chmod(0)  # A file that this check cannot read stops it neither at the start nor at the end.
        with redirect_stderr(io.StringIO()), worktree.heavy_lock(path, ["job"], 10):
            pass
        self.assertTrue(holder.exists())
        holder.unlink()
        os.mkfifo(holder)
        code = ("import sys, pathlib; from scripts import worktree_check as w; p = pathlib.Path(sys.argv[1])\n"
                "with w.heavy_lock(p, ['job'], 10): print(w.last_holder(p.with_suffix('.holder')))")
        done = subprocess.run((sys.executable, "-B", "-c", code, path), cwd=Path(__file__).parents[1], timeout=20,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(holder.is_fifo())

    def test_a_limit_during_the_start_ends_the_check(self):
        self.child.write_text("""import signal, sys, time
if signal.pthread_sigmask(signal.SIG_BLOCK, ()):
    sys.exit(8)
if "2" in sys.argv:
    time.sleep(30)
""")
        self.assertEqual(worktree.main([], self.root), 0)  # The check has no signal held back.
        started = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            started.append(popen(*args, **kwargs))
            signal.raise_signal(signal.SIGALRM)
            return started[0]

        with (patch.object(subprocess, "Popen", start), redirect_stderr(io.StringIO()),
              tempfile.TemporaryDirectory(dir="/var/tmp") as parent,
              patch.object(worktree, "TEMP_PARENT", Path(parent).resolve())):
            code = worktree.main(["--jobs", "2"], self.root)
            running = started[0].returncode is None
            started[0].kill()
            started[0].wait(10)
            self.assertEqual((code, running, os.listdir(parent)), (124, False, []))

    def test_child_keeps_lock_after_wrapper_is_killed(self):
        self.child.write_text("""import select, sys
print("ready", flush=True)
select.select([sys.stdin], [], [], 20)
""")
        # Keep the killed wrapper's private directories inside the test fixture.
        wrapper = """from pathlib import Path
from scripts import worktree_check as w
import sys
root = Path(sys.argv[1])
w.TEMP_PARENT = root.parent
w.check.git = lambda root, cmd, *args: sys.argv[2] if cmd == "rev-parse" else ""
w.os.getloadavg = lambda: (0, 0, 0)
raise SystemExit(w.main([], root))
"""
        command = [sys.executable, "-B", "-c", wrapper, self.root, self.main / ".git"]
        with subprocess.Popen(command, cwd=worktree.check.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                self.assertTrue(select.select([proc.stdout], [], [], 10)[0])
                self.assertEqual(proc.stdout.readline(), b"ready\n")
            finally:
                proc.kill()
                proc.wait(timeout=10)
            with (self.home / ".cache/heavy-jobs/heavy.lock").open() as lock:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                proc.stdin.close()  # EOF lets the child exit.
                deadline = time.monotonic() + 10
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            self.fail("lock still held after child exit")
                        time.sleep(0.01)

    def test_check_directories_are_outside_checkouts_and_home(self):
        self.child.write_text("""import os
from pathlib import Path
for key in ("HOME", "TMPDIR"):
    path = Path(os.environ[key]).resolve()
    if not path.is_dir():
        raise SystemExit(8)
    Path(key).write_text(str(path))
""")
        self.assertEqual(worktree.main([], self.root), 0)
        for key in ("HOME", "TMPDIR"):
            path = Path((self.root / key).read_text())
            for parent in (self.root, self.main, self.home):
                self.assertFalse(path.is_relative_to(parent))
            self.assertFalse(path.exists())

    def lock_is_free(self):
        with (self.home / ".cache/heavy-jobs/heavy.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    def test_the_wait_for_the_load_never_holds_the_lock(self):
        (self.home / ".cache/heavy-jobs").mkdir(parents=True)
        # High at the start, low, high again with the lock in hand, then low until the end.
        loads = [9, 1, 9, 9]
        self.load.side_effect = lambda: (loads.pop(0) if loads else 1, 0, 0)
        free = []
        self.child.write_text("raise SystemExit(7)")
        real_run = worktree.run_check

        def run(*args):
            free.append(self.lock_is_free())
            return real_run(*args)

        with (patch.object(worktree.time, "sleep", side_effect=lambda _seconds: free.append(self.lock_is_free())),
              patch.object(worktree, "run_check", side_effect=run), redirect_stderr(io.StringIO())):
            self.assertEqual(worktree.main([], self.root), 7)
        self.assertEqual(loads, [])
        self.assertEqual((set(free[:-1]), free[-1]), ({True}, False))

    def test_the_limit_ends_the_check_and_leaves_nothing(self):
        copy = self.package("missing")
        ran = self.root / "ran"
        self.child.write_text(f"""import os, signal, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path({str(ran)!r}).write_text(" ".join((str(os.getpid()), os.environ["HOME"], os.environ["TMPDIR"])))
os.kill(os.getppid(), signal.SIGALRM)  # The end of the time, as soon as the check runs.
time.sleep(30)
""")
        copytree = shutil.copytree

        def slow_copy(*args, **kwargs):
            copytree(*args, **kwargs)
            time.sleep(30)

        for copying, limit in ((slow_copy, "1"), (copytree, "600")):
            with patch.object(shutil, "copytree", copying), redirect_stderr(io.StringIO()):
                self.assertEqual(worktree.main(["--limit", limit], self.root), 124)
            self.assertTrue(self.lock_is_free())
            self.assertFalse((self.home / ".cache/heavy-jobs/heavy.holder").exists())
            self.assertFalse(os.path.lexists(copy))
            self.assertFalse(list(copy.parent.glob(".wt-*")))
        pid, *folders = ran.read_text().split()
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid), 0)
        self.assertFalse([folder for folder in folders if os.path.lexists(folder)])

    def test_a_check_inside_the_lane_of_commandr_stops_at_once(self):
        holder = self.home / ".cache/heavy-jobs/heavy.holder"
        holder.parent.mkdir(parents=True)
        holder.write_text(f"repository=x command=y pid={os.getpid()} start=z limit=600\n")
        with (holder.with_suffix(".lock").open("a") as lock, redirect_stderr(io.StringIO()),
              patch.object(worktree.time, "sleep", side_effect=AssertionError("it waits for its own parent")),
              patch.dict(os.environ, _COMMANDR_HEAVY_PID=str(os.getpid()))):
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(worktree.main([], self.root), 1)
            self.assertTrue(holder.exists())

    def test_high_load_delays_start_and_reports_load_at_deadline(self):
        self.load.return_value = (9.75, 0, 0)
        clock = 0
        error = io.StringIO()

        def advance(seconds):
            nonlocal clock
            clock += seconds

        def start(*args):
            self.assertGreaterEqual(clock, 3)
            self.assertIn("9.75", error.getvalue())
            return 0

        with (patch.object(worktree.time, "monotonic", side_effect=lambda: clock),
              patch.object(worktree.time, "sleep", side_effect=advance),
              patch.object(worktree, "run_check", side_effect=start) as run,
              redirect_stderr(error)):
            self.assertEqual(worktree.main(["--load-timeout", "3"], self.root), 0)
            run.assert_called()


if __name__ == "__main__":
    unittest.main()

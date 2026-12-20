"""Offline worktree checks with a scratch home, lock and main checkout."""
from contextlib import ExitStack, redirect_stderr
import fcntl
import io
import json
import os
from pathlib import Path
import select
import shutil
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

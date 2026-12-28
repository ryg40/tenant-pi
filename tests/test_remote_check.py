"""scripts/remote_check.py with a stand-in for ssh: a bash with another home on this computer."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import check

sys.path.insert(0, str(check.ROOT / "scripts"))
import publish_portable  # noqa: E402

NO_RESULT = 3
# The check of the test commit. The file `mode` in the other home selects what it does.
CHECK = """import json, os, pathlib, signal, subprocess, time
import check
home = pathlib.Path.home()
mode = (home / "mode").read_text()
run = pathlib.Path.cwd().parent
(home / "folders").write_text(" ".join(oct(folder.stat().st_mode & 0o777) for folder in (run.parent, run)))
git = lambda *args: subprocess.run(("git", *args), check=True, text=True, stdout=subprocess.PIPE).stdout.strip()
if mode == "limit":
    raise SystemExit(124)
if mode == "cut":
    # A process in a session of its own, which the end of the check alone would leave behind.
    left = subprocess.Popen(("sleep", "600"), start_new_session=True)
    (home / "left").write_text(str(left.pid))
    os.kill(int((home / "connection").read_text()), signal.SIGKILL)
    time.sleep(600)
# In the mode "other run" another check of the same tree writes its stamp into the shared clone meanwhile.
repository = home / "tenant-pi/.git" if mode == "other run" else git("rev-parse", "--path-format=absolute", "--git-common-dir")
stamps = pathlib.Path(repository, "check-stamps")
stamps.mkdir(exist_ok=True)
(stamps / git("rev-parse", "HEAD^{tree}")).write_text(json.dumps({
    "checkSetVersion": check.CHECK_SET_VERSION, "tests": 1, "skipped": 0, "resultLines": ["check: passed"], "when": ""}))
if mode == "other tree":
    git("rm", "-q", "extra")
    git("-c", "user.name=t", "-c", "user.email=t", "commit", "-qm", "other")
print("check: passed")
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "the other machine is a Linux")
class RemoteCheck(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.root = base / "home", base / "root"
        self.home.mkdir()
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "scripts/worktree_check.py").write_text(CHECK)
        for name in ("check.py", "remote_check.py"):
            shutil.copy2(check.ROOT / "scripts" / name, self.root / "scripts" / name)
        # This computer can have less free memory than a real run needs.
        host = (check.ROOT / "scripts/remote_check_host.py").read_text()
        self.host = self.root / "scripts/remote_check_host.py"
        self.host.write_text(host.replace("MIN_AVAILABLE_MB = 4096", "MIN_AVAILABLE_MB = 0"))
        (self.root / "extra").write_text("extra\n")
        for args in (("init", "-q"), ("add", "."),
                     ("-c", "user.name=t", "-c", "user.email=t", "commit", "-qm", "one")):
            check.git(self.root, *args)
        subprocess.run(("git", "init", "-q", str(self.home / "tenant-pi")), check=True)
        # The first cat stands for the connection: with its end the other side gets no more input.
        connection = self.home / "connection"
        ssh = f"sh -c 'echo $$ > {connection}; exec cat' | (umask 022; HOME={self.home} bash; kill $(cat {connection}))"
        settings = base / "config/herdr-skill/remote-check.json"
        settings.parent.mkdir(parents=True)
        settings.touch(mode=0o600)
        settings.write_text(json.dumps({"command": ["sh", "-c", ssh]}))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(base / "config")))
        self.stamp = check.remote_stamp_path(self.root, check.clean_tree(self.root))

    def remote(self, mode, *args):
        (self.home / "mode").write_text(mode)
        return subprocess.run((sys.executable, self.root / "scripts/remote_check.py", *args),
                              capture_output=True).returncode

    def status(self):
        with redirect_stdout(io.StringIO()) as output:
            check.main(["--stamp-status"], self.root)
        return output.getvalue()

    def test_publisher_refuses_a_remote_stamp(self):
        self.assertEqual(self.remote("pass"), 0)
        local = check.stamp_path(self.root, check.clean_tree(self.root))
        self.assertFalse(local.exists())
        shutil.copy2(self.stamp, local)  # Even in the place of a local stamp it does not count.
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(SystemExit, "no snapshot built"):
            publish_portable.check_set(self.root)

    def test_another_tree_gives_no_stamp(self):
        self.assertEqual(self.remote("other tree"), NO_RESULT)
        self.assertFalse(self.stamp.exists())

    def test_the_time_limit_there_is_no_failed_check(self):
        self.assertEqual(self.remote("limit"), NO_RESULT)
        self.assertFalse(self.stamp.exists())

    def test_stamp_of_another_run_does_not_count(self):
        self.assertEqual(self.remote("other run"), NO_RESULT)
        self.assertFalse(self.stamp.exists())

    def test_uncommitted_part_for_the_other_side_stays_here(self):
        self.host.write_text("raise SystemExit('not committed')\n")
        self.assertEqual(self.remote("pass", "HEAD"), 0)

    def test_broken_remote_stamp_is_no_stamp(self):
        self.assertEqual(self.remote("pass"), 0)
        self.assertIn("remote stamp", self.status())
        whole = self.stamp.read_text()
        commit = check.git(self.root, "rev-parse", "HEAD")
        for broken in ("", whole[:-9], whole.replace(commit, "0" * 40), whole.replace(self.stamp.stem, "0" * 40)):
            with self.subTest(broken):
                self.stamp.write_text(broken)
                self.assertNotIn("remote stamp", self.status())

    def test_lost_connection_gives_no_stamp_and_leaves_no_check(self):
        self.assertEqual(self.remote("cut"), NO_RESULT)
        self.assertFalse(self.stamp.exists())
        left = Path("/proc") / (self.home / "left").read_text()
        for _ in range(50):
            if not left.exists():
                break
            time.sleep(0.1)
        self.assertFalse(left.exists())

    def test_next_run_ends_only_a_process_of_an_earlier_run(self):
        folder = self.home / ".cache/remote-check"
        self.assertEqual(self.remote("pass"), 0)
        self.assertEqual((self.home / "folders").read_text(), "0o700 0o700")
        earlier = folder / ("0a" * 8)  # What a killed run leaves: its folder, and a process with the folder as its mark.
        for name in (earlier, folder / "unrelated"):
            name.mkdir()
        file, link = folder / ("0c" * 8), folder / ("0d" * 8)  # No run made these, so they are no marks.
        file.touch()
        link.symlink_to(earlier)
        processes = []
        for mark in (earlier, f"{earlier}0", earlier / "unrelated", folder / "unrelated", folder / ("0b" * 8), file,
                     link):
            process = subprocess.Popen(("sleep", "600"), env=dict(os.environ, REMOTE_CHECK_RUN=str(mark)))
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            processes.append(process)
        self.assertEqual(self.remote("pass"), 0)
        self.assertEqual([process.poll() for process in processes], [-signal.SIGKILL] + [None] * 6)


if __name__ == "__main__":
    unittest.main()

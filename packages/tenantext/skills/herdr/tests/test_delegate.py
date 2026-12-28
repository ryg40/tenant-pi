"""delegate.py sends the task one time, keeps the exit code of the failed step, and appends one notes line.

The fakes replace spawn.py, ask.py and watch.py in a copy of the scripts. No Herdr server is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from harness_edition import copy_edition_markers, shipped

# The harness of the task pane: claude in the full edition, pi in the core edition (the flow is the same).
HARNESS = shipped("claude", "pi")[0]

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Each fake logs its name and arguments, then exits with the code of its variable.
FAKE = '''#!/usr/bin/env python3
import json, os, sys
name = os.path.basename(sys.argv[0])
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps([name] + sys.argv[1:]) + "\\n")
code = int(os.environ.get({var!r}, "0"))
if name == "ask.py" and os.environ.get("FAKE_ASK_OUT"):
    print(os.environ["FAKE_ASK_OUT"] * int(os.environ.get("FAKE_ASK_REPEAT", "1")))
if name == "watch.py":
    print(os.environ.get("FAKE_WATCH_OUT", ""))
if name == "spawn.py" and code == 0:
    print(json.dumps({{"pane_id": "w:task", "name": "proj-worker-1", "say": "proj/worker1", "harness": "claude",
                      "model": "m", "thinking": "high"}}))
if name == "watch.py" and code == 0:
    with open(sys.argv[sys.argv.index("--file") + 1], "w") as f:
        f.write("# Result\\n\\nVerdict: done\\n")
sys.exit(code)
'''


class Delegate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-delegate-test-")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        scripts = os.path.join(self.root, "skill", "scripts")
        os.makedirs(scripts)
        for name in ("delegate.py", "_common.py"):
            shutil.copy(os.path.join(SKILL, "scripts", name), scripts)
        copy_edition_markers(scripts)
        for name in ("contract.json", "roles.json"):
            shutil.copy(os.path.join(SKILL, name), os.path.join(self.root, "skill"))
        for name, var in (("spawn.py", "FAKE_SPAWN_EXIT"), ("ask.py", "FAKE_ASK_EXIT"), ("watch.py", "FAKE_WATCH_EXIT")):
            with open(os.path.join(scripts, name), "w", encoding="utf-8") as f:
                f.write(FAKE.format(var=var))
        self.script = os.path.join(scripts, "delegate.py")
        self.task = os.path.join(self.root, "TASK.md")
        with open(self.task, "w", encoding="utf-8") as f:
            f.write("Write the result file.\n")
        self.result = os.path.join(self.root, "RESULT.md")
        self.log = os.path.join(self.root, "log.jsonl")
        # No HC_TERMINAL_ID: the Herdr 1 backend, with no process check.
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.root, "FAKE_LOG": self.log,
                    "HERDR_ENV": "1", "HERDR_PANE_ID": "w:me", "HERDR_SKILL_STATE_DIR": os.path.join(self.root, "state")}

    def argv(self, *extra):
        return [sys.executable, self.script, "--harness", HARNESS, "--role", "worker", "--model", "m",
                "--task", self.task, "--result", self.result, "--timeout", "5", *extra]

    def run_delegate(self, *extra, **fake):
        for path in (self.log, self.result):
            if os.path.exists(path):
                os.remove(path)
        p = subprocess.run(self.argv(*extra), env=dict(self.env, **fake), capture_output=True, text=True, timeout=60)
        return p, self.calls()

    def calls(self):
        try:
            with open(self.log, encoding="utf-8") as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def test_the_task_is_sent_one_time_and_the_exit_code_of_the_step_comes_through(self):
        for ask, watch in ((124, 0), (124, 124), (124, 4), (0, 124), (4, None)):
            with self.subTest(ask=ask, watch=watch):
                p, calls = self.run_delegate(FAKE_ASK_EXIT=str(ask), FAKE_WATCH_EXIT=str(watch or 0))
                sends = [c for c in calls if c[0] == "ask.py"]
                self.assertEqual(len(sends), 1)
                self.assertIn("w:task", sends[0])
                self.assertEqual(sends[0][sends[0].index("--file") + 1], self.task)
                self.assertEqual(p.returncode, ask if watch is None else watch, p.stdout + p.stderr)
                self.assertEqual(any(c[0] == "watch.py" for c in calls), watch is not None)

    def test_a_stop_after_the_send_goes_to_the_wait_and_a_refused_send_does_not(self):
        shown = "BLOCKED: the target stopped.\n--- screen tail ---\nWhich file?"
        p, calls = self.run_delegate(FAKE_ASK_EXIT="4", FAKE_ASK_OUT=shown, FAKE_WATCH_EXIT="4")
        self.assertEqual((p.returncode, [c[0] for c in calls].count("ask.py"), calls[-1][0]), (4, 1, "watch.py"))
        self.assertIn("--stopped", calls[-1])
        self.assertIn("Which file?", p.stdout)  # the wait itself read no screen
        p, _ = self.run_delegate(FAKE_ASK_EXIT="4", FAKE_ASK_OUT=shown, FAKE_WATCH_EXIT="4",
                                 FAKE_WATCH_OUT="BLOCKED: the pane waits.\n--- screen tail ---\n")
        self.assertNotIn("Which file?", p.stdout)  # it read an empty screen of a later stop
        p, calls = self.run_delegate(FAKE_ASK_EXIT="4", FAKE_ASK_OUT="NOT SENT: the target waits.")
        self.assertEqual((p.returncode, calls[-1][0]), (4, "ask.py"))

    def test_a_failed_spawn_keeps_its_exit_code_and_sends_nothing(self):
        p, calls = self.run_delegate(FAKE_SPAWN_EXIT="5")
        self.assertEqual(p.returncode, 5, p.stdout + p.stderr)
        self.assertEqual([c[0] for c in calls], ["spawn.py"])

    def test_a_bad_review_option_or_another_role_starts_nothing(self):
        for args in (("--reviews", "two words"), ("--reviews", "/a/path"), ("--reviews", "a..b..c"), ("--reviews", ""),
                     ("--reviews", "a" * 201), ("--reviews", "main\n"), ("--round", "0"), ("--round", "100"),
                     ("--round", "x")):
            with self.subTest(args=args):
                p, calls = self.run_delegate("--role", "reviewer", *args)
                self.assertEqual((p.returncode, calls), (2, []))
        p, calls = self.run_delegate("--reviews", "main")  # the role worker
        self.assertEqual((p.returncode, calls), (2, []))
        p, calls = self.run_delegate("--role", "reviewer", "--reviews", "main..HEAD~1", "--round", "2")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_notes_gets_one_appended_line_and_keeps_the_earlier_content(self):
        notes = os.path.join(self.root, "NOTES.md")
        before = "# Session\n\n- earlier line\n"
        with open(notes, "w", encoding="utf-8") as f:
            f.write(before)
        p, _ = self.run_delegate("--notes", notes)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        with open(notes, encoding="utf-8") as f:
            after = f.read()
        self.assertTrue(after.startswith(before))
        added = after[len(before):]
        self.assertEqual((added.count("\n"), added.endswith("\n")), (1, True))

    def test_notes_that_end_with_a_multibyte_character_and_no_newline_still_get_one_line(self):
        notes = os.path.join(self.root, "NOTES.md")
        before = "# Session café".encode("utf-8")
        with open(notes, "wb") as f:
            f.write(before)
        p, calls = self.run_delegate("--notes", notes)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("watch.py", [c[0] for c in calls])
        with open(notes, "rb") as f:
            after = f.read()
        self.assertTrue(after.startswith(before))
        added = after[len(before):]
        self.assertEqual((added[:1], added.count(b"\n"), added.endswith(b"\n")), (b"\n", 2, True))

    def test_a_stop_while_delegate_prints_a_large_output_still_names_the_pane_and_the_close_command(self):
        # ask.py fails with about 256 KB of output: delegate.py blocks in its print of it, as the pipe holds less.
        env = dict(self.env, FAKE_ASK_EXIT="1", FAKE_ASK_OUT="x" * 1023, FAKE_ASK_REPEAT="256")
        p = subprocess.Popen(self.argv(), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if os.path.exists(self.log) and len(self.calls()) == 2:
                try:
                    with open(f"/proc/{p.pid}/wchan", encoding="utf-8") as f:
                        if f.read().strip() in ("pipe_write", "anon_pipe_write"):  # the newer kernel name
                            break
                except OSError:  # no /proc: give delegate.py the time to reach its print
                    time.sleep(1)
                    break
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 143, err[-2000:])
        words = out[out.rfind("x" * 100) + 100:].split()  # the output after the one of ask.py
        self.assertIn("(w:task)", words)
        self.assertIn("close.py", [os.path.basename(word) for word in words])


if __name__ == "__main__":
    unittest.main()

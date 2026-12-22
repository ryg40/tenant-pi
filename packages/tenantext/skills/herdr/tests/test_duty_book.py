"""The duty book in the task ledger: no write loses an open duty, and no caller without authority writes one.

The fake terminals and the helpers are those of test_task_ledger.py; the real watch.py, duty.py and _common.py run.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import subprocess
import sys
import time
import unittest

import test_task_ledger as ledger

SPACE = ledger.SPACE


class DutyBook(unittest.TestCase):
    # Borrowed one by one: a subclass would run each test of the ledger again.
    setUp, edit, live, terminal, record = (getattr(ledger.Ledger, name) for name in (
        "setUp", "edit", "live", "terminal", "record"))
    coordinator, ask_spec, task_pane, call, prompt = (getattr(ledger.Ledger, name) for name in (
        "coordinator", "ask_spec", "task_pane", "call", "prompt"))
    held_lock, until = ledger.Ledger.held_lock, ledger.Ledger.until

    def argv(self, *args):
        return [sys.executable, os.path.join(os.path.dirname(self.watch), "duty.py"), *args]

    def duty(self, *args, me="tA", env=None):
        return subprocess.run(self.argv(*args), env=dict(self.env, HC_TERMINAL_ID=me, **(env or {})),
                              capture_output=True, text=True, timeout=60)

    @property
    def folder(self):
        return os.path.join(self.state_dir, "spaces", f"core-{SPACE}")

    def book(self):
        with open(os.path.join(self.folder, "tasks.json"), encoding="utf-8") as f:
            return json.load(f)

    def start(self, pane, *args, me="tA", check=True):
        return self.call(me, "--register", "--pane", pane, "--prompt-file", self.prompt(pane), *args, check=check)

    @unittest.skipIf(os.geteuid() == 0, "root writes into a read-only folder")
    def test_a_failed_ledger_write_keeps_the_open_duty_and_adds_no_task(self):
        self.task_pane("t1", "worker")
        self.task_pane("t2", "worker")
        self.start("t1", "--then", "merge it", "--duty", "round")
        before = self.book()
        os.chmod(self.folder, 0o500)
        try:
            codes = [self.start("t2", "--then", "other", "--duty", "round", check=False).returncode,
                     self.duty("then", "round", "other").returncode]
        finally:
            os.chmod(self.folder, 0o700)
        self.assertNotIn(0, codes)
        self.assertEqual(self.book(), before)

    def test_an_open_duty_stays_when_its_task_leaves_the_ledger(self):
        self.task_pane("t1", "worker")
        self.start("t1", "--then", "merge it", "--duty", "round")
        data = self.book()
        old = time.time() - 30 * 86400
        (key, task), = data["tasks"].items()
        task.update(state="collected", registered_at=old, collected={"at": old})
        data["duties"]["round"]["at"] = old
        with open(os.path.join(self.folder, "tasks.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(self.duty("add", "--kind", "limit", "--text", "no push").returncode, 0)
        after = self.book()
        self.assertNotIn(key, after["tasks"])
        self.assertEqual(after["duties"]["round"], data["duties"]["round"])

    def test_a_damaged_row_stops_no_other_work_and_stays(self):
        self.task_pane("t1", "worker")
        self.start("t1", "--then", "merge it", "--duty", "round")
        data = self.book()
        (key, _), = data["tasks"].items()
        damaged = {"list": ["x"], "tasks": {"tasks": 5, "then": "x"}, "key": {"tasks": [[key]], "then": "x"},
                   "then": {"tasks": [key], "then": 7}, "time": {"tasks": [], "closed": {"at": False}}}
        damaged = {name: dict(row, id=name) if isinstance(row, dict) else row for name, row in damaged.items()}
        data["duties"].update(damaged)
        with open(os.path.join(self.folder, "tasks.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.call("tA", "--task", key, "--space", SPACE, check=False)
        page = json.loads(self.call("tA", "--collect", "--json", "--session", "s1").stdout)
        self.assertIn("merge it", page["text"])
        self.assertIn("damaged", page["text"])
        self.assertEqual(self.duty("add", "--kind", "limit", "--text", "no push", "--id", "limit").returncode, 0)
        self.assertNotEqual(self.duty("then", "then", "other").returncode, 0)
        duties = self.book()["duties"]
        self.assertEqual({name: duties.get(name) for name in damaged}, damaged)
        self.assertIn("limit", duties)

    def test_a_close_with_no_proof_that_exists_is_refused(self):
        for name in ("one", "gone"):
            self.assertEqual(self.duty("add", "--kind", "step", "--text", "merge", "--id", name).returncode, 0)
        result = os.path.join(self.root, "RESULT.md")
        with open(result, "w", encoding="utf-8") as f:
            f.write("Verdict: done\n")
        self.assertEqual(self.duty("close", "gone", "--proof", f"result:{result}").returncode, 0)
        repo = os.path.join(self.root, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True, env=self.env)
        empty = os.path.join(self.root, "empty.md")
        open(empty, "w").close()
        before = self.book()
        for proof in ([], ["none"], ["commit:" + "a" * 40, "--repo", repo], ["commit:" + "a" * 40],
                      [f"result:{empty}"], [f"result:{result}.absent"], ["word:gone"], ["row:absent"], ["row:one"],
                      ["row:gone"]):
            with self.subTest(proof=proof):
                self.assertNotEqual(self.duty("close", "one", *(["--proof", *proof] if proof else [])).returncode, 0)
                self.assertEqual(self.book(), before)

    def test_a_caller_that_is_no_live_coordinator_writes_no_duty(self):
        self.assertEqual(self.duty("add", "--kind", "step", "--text", "merge", "--id", "one").returncode, 0)
        before = self.book()
        self.terminal("tR", "retired-coordinator", None)
        self.record("tR", role="coordinator", session="primary")
        self.coordinator("tP", handoff_attempt="a" * 32, handoff_file=os.path.join(self.root, "handoff.md"))
        self.task_pane("tW", "worker")
        for me in ("tR", "tP", "tW"):
            self.task_pane(f"{me}x", "worker", owner=me)
            for args in (("add", "--kind", "step", "--text", "x"), ("then", "one", "x"), ("check", "--then", "x")):
                with self.subTest(me=me, args=args):
                    self.assertNotEqual(self.duty(*args, me=me).returncode, 0)
            with self.subTest(me=me, args="--register"):
                self.assertNotEqual(self.start(f"{me}x", "--then", "x", me=me, check=False).returncode, 0)
        self.assertEqual(self.book(), before)

    def test_a_loss_of_authority_during_the_call_stops_the_write(self):
        self.assertEqual(self.duty("add", "--kind", "step", "--text", "merge", "--id", "one").returncode, 0)
        before = self.book()
        for role in ("retired-coordinator", "worker"):
            with self.subTest(role=role):
                self.edit(lambda terms, _: terms["tA"]["labels"].update({"skill.role": "coordinator"}))
                self.write_during_a_role_change(role)
                self.assertEqual(self.book(), before)

    def write_during_a_role_change(self, role):
        lock = os.path.join(self.folder, "tasks.lock")
        with self.held_lock():
            p = subprocess.Popen(self.argv("then", "one", "x"), env=dict(self.env, HC_TERMINAL_ID="tA"),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            def waits():  # the first checks passed: the process has the lock file open
                self.assertIsNone(p.poll())
                try:
                    return any(os.path.realpath(f"/proc/{p.pid}/fd/{fd}") == lock
                               for fd in os.listdir(f"/proc/{p.pid}/fd"))
                except OSError:  # macOS has no /proc
                    time.sleep(3)
                    return True
            self.until(waits, "the wait for the lock")
            self.edit(lambda terms, _: terms["tA"]["labels"].update({"skill.role": role}))
        p.communicate(timeout=60)
        self.assertNotEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()

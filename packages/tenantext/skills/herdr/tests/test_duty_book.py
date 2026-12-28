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

import test_edition_markers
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

    def word(self, text, me="tA"):
        """The notes in the book after the input `text`, oldest first."""
        p = subprocess.run(self.argv("word", "--hook", "pi", "--parent", str(os.getpid())), text=True, capture_output=True,
                           env=dict(self.env, HC_TERMINAL_ID=me), input=json.dumps({"text": text}), timeout=60)
        self.assertEqual((p.returncode, p.stderr), (0, ""), p.stderr)
        path = os.path.join(self.folder, "tasks.json")
        rows = self.book().get("duties", {}) if os.path.exists(path) else {}
        return [row["text"] for row in sorted(rows.values(), key=lambda row: row["at"]) if row["kind"] == "word"]

    def test_a_typed_text_beside_or_between_forwarded_messages_is_in_the_book(self):
        first = '<hc from="t9 x">the opener <hc from="t8 y"> is not cut</hc>'
        texts = ["no push today <hc from=\"t9 x\">done</hc>", f"{first}\ndo not merge\n<hc from=\"t8 y\">build done</hc>"]
        for number, text in enumerate(texts):
            self.assertEqual(self.word(text), texts[:number + 1])

    def test_a_note_and_a_row_sorted_from_it_are_no_proof(self):
        self.word("merge it")
        note, = self.book()["duties"]
        self.duty("add", "--kind", "step", "--text", "merge", "--id", "merge")
        self.assertEqual(self.duty("close", "merge", "--proof", f"word:{note}").returncode, 2)
        self.assertEqual(self.duty("close", "merge", "--proof", f"row:{note}").returncode, 2)
        self.assertEqual(self.duty("sort", note, "--kind", "decision", "--id", "sorted").returncode, 0)
        self.assertEqual(self.duty("close", "merge", "--proof", "row:sorted").returncode, 2)
        self.assertIsNone(self.book()["duties"]["merge"]["closed"])

    def test_a_note_takes_no_task_and_a_word_with_open_work_closes_only_with_a_proof(self):
        self.task_pane("t1", "worker")
        self.word("merge it")
        note, = self.book()["duties"]
        before = self.book()
        self.assertEqual(self.duty("check", "--duty", note, "--then", "merge").returncode, 2)  # before a pane or a send
        self.assertEqual(self.start("t1", "--duty", note, "--then", "merge", check=False).returncode, 5)
        self.assertEqual(self.duty("then", note, "merge").returncode, 2)
        self.assertEqual(self.book(), before)
        self.assertEqual(self.duty("add", "--kind", "word", "--text", "merge it", "--id", "step", "--then", "merge").returncode, 0)
        self.assertEqual(self.duty("add", "--kind", "word", "--text", "merge it", "--id", "task").returncode, 0)
        self.start("t1", "--duty", "task")
        before = self.book()
        for name in ("step", "task"):
            for args in (("sort", name, "--kind", "decision"), ("close", name, "--proof", "none")):
                with self.subTest(args=args):
                    self.assertEqual(self.duty(*args).returncode, 2)
        self.assertEqual(self.book(), before)

    def test_a_forwarded_message_alone_and_a_task_pane_write_no_note(self):
        self.task_pane("tW", "worker")
        block = '<hc from="t9 x">do this</hc>'
        for text, me in ((block, "tA"), (f'<pasted_content id="a1">\n{block}\n</pasted_content id="a1">', "tA"),
                         ('<hc from="t9 x">the tags <hc> and <hc from="t8 y"> stay open</hc>', "tA"),
                         ("<task-notification>\n<status>done</status>\n</task-notification>", "tA"), ("typed", "tW")):
            with self.subTest(text=text, me=me):
                self.assertEqual(self.word(text, me=me), [])
        # Without its marker file a harness is not in the kit edition: its hook is refused, also before the pane counts.
        scripts = os.path.dirname(self.watch)
        for marker in test_edition_markers.MARKERS:  # the core edition has none of them: the refusal counts there too
            if os.path.exists(os.path.join(scripts, marker)):
                os.remove(os.path.join(scripts, marker))
            harness = marker.removeprefix("harness_").removesuffix(".py")
            self.assertEqual(self.duty("word", "--hook", harness, "--parent", "1", me="tW").returncode, 2, harness)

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

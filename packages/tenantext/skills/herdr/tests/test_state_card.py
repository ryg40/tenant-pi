"""The state card (state_card.py) shows each limit and order of its sources, and no text that must stay hidden.

The fake terminals are those of test_task_ledger.py; the real state_card.py runs.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import re
import subprocess
import sys
import unittest

import test_duty_book as book

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import _common  # noqa: E402

EXIT = {name: entry["code"] for name, entry in _common.CONTRACT["state_card"]["exit"].items()}
HIDDEN = "marker-(one|two)"  # no output shows one of these texts


class Card(unittest.TestCase):
    edit, terminal, record, coordinator, ask_spec, task_pane, call, prompt = (getattr(book.DutyBook, name) for name in (
        "edit", "terminal", "record", "coordinator", "ask_spec", "task_pane", "call", "prompt"))
    argv, duty, folder, book, start, word = (vars(book.DutyBook)[name] for name in (
        "argv", "duty", "folder", "book", "start", "word"))

    def setUp(self):
        """The coordinator tA with a repository and a transcript, so that each source of its card can be read."""
        book.DutyBook.setUp(self)
        self.config = os.path.join(self.root, "config")
        os.makedirs(os.path.join(self.config, "herdr-skill"))
        self.repo = os.path.join(self.root, "repo")
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t", "commit", "-q", "--allow-empty",
                        "-m", "first"], check=True)
        self.session = os.path.join(self.root, "session.jsonl")
        self.write(self.session, json.dumps({"type": "session", "cwd": self.repo}) + "\n")
        self.edit(lambda terminals, _: terminals["tA"].update(cwd=self.repo))

    @staticmethod
    def write(path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def card(self, *args):
        script = os.path.join(os.path.dirname(self.watch), "state_card.py")
        return subprocess.run([sys.executable, script, *args], cwd=self.repo, capture_output=True, text=True, timeout=60, env=dict(
            self.env, HC_TERMINAL_ID="tA", XDG_CONFIG_HOME=self.config, PI_SESSION_FILE=self.session))

    def shown(self):
        """(the text of the card, {ID: (kind, True when not read, text)} of its rows)."""
        done = self.card()
        self.assertEqual(done.returncode, EXIT["done"], done.stderr)
        self.assertNotRegex(done.stderr, HIDDEN)
        return done.stdout, {name: (kind, bool(unread), text) for name, kind, unread, text in re.findall(
            r"^- (.+?) \[([a-z]+)(, not read)?\] (.*)$", done.stdout, re.M)}

    def save_book(self, data):
        self.write(os.path.join(self.folder, "tasks.json"), json.dumps(data))

    def add(self, kind, name, text):
        self.assertEqual(self.duty("add", "--kind", kind, "--text", text, "--id", name).returncode, 0)

    def test_each_limit_stands_on_a_page_and_page_one_names_it(self):
        self.add("limit", "limit-0", "first")
        data = self.book()
        for number in range(1, 60):
            name = f"limit-{number}"
            data["duties"][name] = dict(data["duties"]["limit-0"], id=name, text=f"rule {number} " + "x" * 300 + f" end{number}")
        self.save_book(data)
        text, rows = self.shown()
        one, two = re.split(r"^# Page two .*$", text, flags=re.M)
        self.assertTrue(two)
        for number in range(60):
            self.assertIn(f"limit-{number}", one.replace(",", " ").split())
            self.assertEqual(rows[f"limit-{number}"], ("limit", False, data["duties"][f"limit-{number}"]["text"]))

    def test_an_invalid_later_line_keeps_the_order(self):
        order = {"id": "20260101-aaaaaa", "at": "2026-01-01T00:00:00Z", "text": "freeze: no merge", "scope": "all", "state": "open"}
        lines = [order, dict(order, state="over"), dict(order, state="ended", scope=[]), dict(order, id="20260102-bbbbbb", text="")]
        self.write(os.path.join(self.config, "herdr-skill", "orders.jsonl"), "\n".join(map(json.dumps, lines)) + "\n{")
        orders = {name: row for name, row in self.shown()[1].items() if row[0] == "order"}
        self.assertIn(order["text"], orders.pop(order["id"])[2])
        self.assertTrue(all(unread for _, unread, _ in orders.values()))
        self.assertEqual({int(n) for _, _, text in orders.values() for n in re.findall(r"\b\d+\b", text)}, {2, 3, 4, 5})

    def test_one_damaged_task_hides_no_other_task_and_no_duty(self):
        self.task_pane("t1", "worker")
        self.start("t1", "--then", "merge it", "--duty", "round")
        self.add("limit", "freeze", "no push")
        data = self.book()
        (sound, _), = data["tasks"].items()
        data["tasks"].update({"damaged-null": None, "damaged-fields": {"state": "sent"}})
        self.save_book(data)
        _, rows = self.shown()
        for name in ("damaged-null", "damaged-fields"):
            self.assertEqual(rows[name][:2], ("task", True))
        self.assertEqual(rows[sound][:2], ("task", False))
        self.assertEqual(rows["freeze"], ("limit", False, "no push"))
        self.assertIn("round", rows)

    def test_an_unsorted_text_and_a_password_stay_off_the_card(self):
        self.assertEqual(self.word("a typed marker-one"), ["a typed marker-one"])
        note, = self.book()["duties"]
        two = "marker-" + "two"
        texts = [form.replace("VALUE", two) for form in (
            "password: VALUE|VALUE", 'token=a|password="a VALUE"', 'password is a|"VALUE1"', "password (new) is VALUE 1",
            "--password 'a VALUE'", "--token a|--password 'b VALUE'", 'token="a|b VALUE', "token=it's password='a VALUE'",
            "bearer a VALUE", '"api_key": "a VALUE"', "DB_PASS=VALUE", "PRIVATE KEY----- a VALUE", "ssh://VALUE@host.invalid/x",
            "ssh://token=abc|VALUE@host.invalid/x", "https://user@VALUE@host.invalid/x", "ssh://VALUE:password=a@host.invalid",
            'https://host.invalid/?password="a@b VALUE"', "ghp_" + "a" * 16 + "|VALUE",
            "db_pass=VALUE", "DB_Key: VALUE", "password is VALUE -----BEGIN " + "PRIVATE KEY----- 1")]
        self.add("limit", "limit-0", "first")
        data = self.book()
        for number, form in enumerate(texts):
            for name, body in ((f"hidden-{number}", f"use {form}"), (f"next-{number}", "tokens: 315k, no push")):
                data["duties"][name] = dict(data["duties"]["limit-0"], id=name, text=body)
        self.save_book(data)
        text, rows = self.shown()
        self.assertEqual(rows[note][0], "word")
        self.assertNotRegex(text, HIDDEN)
        for number, form in enumerate(texts):
            with self.subTest(form=form):
                self.assertEqual(rows[f"hidden-{number}"][:2], ("limit", False))
                self.assertRegex(rows[f"hidden-{number}"][2], "^use ")
                self.assertEqual(rows[f"next-{number}"], ("limit", False, "tokens: 315k, no push"))


if __name__ == "__main__":
    unittest.main()

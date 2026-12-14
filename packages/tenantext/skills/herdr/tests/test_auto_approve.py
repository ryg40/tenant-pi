"""watch.py --blocked answers an agy permission card only in a space with the auto-approval on, only with the key of
option 1, and at most two times for one card. A fake herdr-core backend (hc get, hc read, hc keys) shows the real
screens of agy in agy-cards/. No Herdr server is needed.

Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
# The same isolation as test_herdr_skill.py, for either order of the test files: _common reads both at import.
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
os.environ.pop("HC_TERMINAL_ID", None)

import auto_approve  # noqa: E402
import watch  # noqa: E402

SPACE = "sp-test-1"
PANE = "t9"
APPS = {"agy": "antigravity", "claude": "claude-code"}


def screen(name):
    with open(os.path.join(HERE, "agy-cards", name), encoding="utf-8") as f:
        return f.read()


class FakePane:
    """One herdr-core terminal. `after_press` gives the screen after each press of a key; None keeps the screen."""

    def __init__(self, text, harness="agy", space=SPACE, after_press=None):
        self.status, self.kind, self.harness, self.space, self.text = "blocked", "permission", harness, space, text
        self.after_press = after_press
        self.keys = []

    def get(self, target):
        return "ok", {"address": target, "state": "live", "labels": {"herdr.space": self.space},
                      "status": {"state": self.status, "kind": self.kind, "app": APPS[self.harness]}}

    def hc(self, *args, timeout=30):
        self.keys.append(args)
        if self.after_press:
            self.after_press(self)
        return 0, {"status": "blocked"}, ""


class AutoApprove(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-auto-approve-test-")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.result = os.path.join(self.root, "RESULT.md")
        for patch in (mock.patch.object(auto_approve, "STATE_DIR", os.path.join(self.root, "state")),
                      mock.patch.object(auto_approve, "CHECK_SECONDS", 0.05),
                      mock.patch.object(auto_approve, "CHECK_POLL", 0.01),
                      mock.patch.object(watch, "POLL_SECONDS", 0.01),
                      mock.patch.object(watch, "STATUS_SECONDS", 0),
                      mock.patch.object(watch, "begin_watch", lambda *a, **k: None)):
            patch.start()
            self.addCleanup(patch.stop)

    def switch_on(self, space=SPACE):
        with contextlib.redirect_stdout(io.StringIO()):
            auto_approve.main(["on", "--owner-word", "yes, approve agy in this space", "--backend", "core",
                               "--space", space])

    def wait(self, pane):
        """Run watch.py --blocked on the fake pane; return (exit code, output)."""
        out = io.StringIO()
        with mock.patch.object(auto_approve, "core_get", pane.get), \
                mock.patch.object(auto_approve, "core_screen", lambda address, lines=60, **k: pane.text), \
                mock.patch.object(auto_approve, "hc", pane.hc), \
                mock.patch.object(watch, "status_reader", lambda p: (lambda: pane.status, lambda: pane.text, "core")), \
                mock.patch.object(sys, "argv", ["watch.py", "--pane", PANE, "--file", self.result, "--timeout", "5",
                                                "--blocked"]), \
                contextlib.redirect_stdout(out):
            try:
                watch.main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def log(self):
        try:
            with open(auto_approve.log_path(), encoding="utf-8") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def test_switch_off_sends_no_key_and_the_wait_ends_with_exit_4(self):
        pane = FakePane(screen("mcp.txt"))
        code, out = self.wait(pane)
        self.assertEqual(code, 4)
        self.assertEqual(pane.keys, [])
        self.assertEqual(self.log(), [])

    def test_switch_on_answers_a_card_with_the_key_of_option_1_only_and_logs_it(self):
        self.switch_on()
        for name, kind in (("mcp.txt", "mcp"), ("mcp-narrow.txt", "mcp"), ("command.txt", "command")):
            with self.subTest(card=name):
                if os.path.exists(self.result):
                    os.replace(self.result, self.result + ".old")

                def done(p):  # the card goes, the agent works and writes its result
                    p.status, p.kind, p.text = "working", None, "working"
                    with open(self.result, "w", encoding="utf-8") as f:
                        f.write("Verdict: done\n")

                pane = FakePane(screen(name), after_press=done)
                code, out = self.wait(pane)
                self.assertEqual(code, 0, out)
                self.assertEqual(pane.keys, [("keys", PANE, "1", "--if-blocked", "permission", "--if-app",
                                              "antigravity", "--json")])
                entry = self.log()[-1]
                self.assertEqual((entry["backend"], entry["space"], entry["pane"], entry["harness"], entry["kind"]),
                                 ("core", SPACE, PANE, "agy", kind))
        self.assertEqual(len(self.log()), 3)

    def test_a_card_with_a_wrapped_reason_logs_the_real_request(self):
        self.switch_on()

        def done(p):
            p.status, p.kind, p.text = "working", None, "working"
            with open(self.result, "w", encoding="utf-8") as f:
                f.write("Verdict: done\n")

        pane = FakePane(screen("command-wrapped-reason.txt"), after_press=done)
        code, out = self.wait(pane)
        self.assertEqual(code, 0, out)
        self.assertEqual(pane.keys, [("keys", PANE, "1", "--if-blocked", "permission", "--if-app",
                                      "antigravity", "--json")])
        entry = self.log()[-1]
        self.assertEqual(entry["kind"], "command")
        self.assertEqual(entry["request"], "chmod -R 777 /tmp/agy-approve-scratch-Dams")

    def test_switch_on_sends_no_key_to_another_screen_harness_or_space(self):
        self.switch_on()
        command = screen("command.txt")
        marker_reason = command.replace(
            "Reason: the auto-run safety check did not complete\n"
            "Requesting permission for:\n"
            "   chmod -R 777 /tmp/agy-approve-scratch-Dams",
            "Requesting permission for:\nReason: Example",
            1,
        )
        self.assertNotEqual(marker_reason, command)
        cases = {"not a card": FakePane(screen("folder-trust.txt")),
                 "marker then reason": FakePane(marker_reason),
                 "another harness": FakePane(screen("mcp.txt"), harness="claude"),
                 "another space": FakePane(screen("mcp.txt"), space="sp-test-2")}
        for case, pane in cases.items():
            with self.subTest(case=case):
                code, out = self.wait(pane)
                self.assertEqual(code, 4)
                self.assertEqual(pane.keys, [])
        self.assertEqual(self.log(), [])

    def test_a_card_that_stays_after_the_second_press_ends_with_exit_4_and_no_third_key(self):
        self.switch_on()
        pane = FakePane(screen("mcp.txt"))  # the screen does not change after a press
        code, out = self.wait(pane)
        self.assertEqual(code, 4)
        self.assertEqual([args[2] for args in pane.keys], ["1", "1"])
        self.assertEqual(len(self.log()), 2)

    def test_a_new_card_after_the_press_is_answered_in_its_own_check_with_its_own_log_line(self):
        self.switch_on()
        first = screen("mcp.txt")
        # agy often shows the card of the next call at once: a command, or one more codemode call. The second codemode
        # card has the same card text; only the history above it is longer.
        called = "● Called 1 MCP tool (codemode/codemode) (ctrl+o to expand)"
        again = first.replace(called, f"{called}\n\n  2\n\n{called}", 1)
        self.assertNotEqual(again, first)
        for name, second in (("command", screen("command.txt")), ("codemode again", again)):
            with self.subTest(second=name):
                if os.path.exists(self.result):
                    os.replace(self.result, self.result + ".old")
                shown, pressed_on, per_check = [second], [], []

                def next_screen(p):  # the first press brings the second card, the second press ends the work
                    pressed_on.append(p.text)
                    if shown:
                        p.text = shown.pop(0)
                    else:
                        p.status, p.kind, p.text = "working", None, "working"
                        with open(self.result, "w", encoding="utf-8") as f:
                            f.write("Verdict: done\n")

                pane = FakePane(first, after_press=next_screen)
                real = auto_approve.answer

                def counted(*args, **kwargs):  # the count of keys that each check of the watcher presses
                    before = len(pane.keys)
                    outcome = real(*args, **kwargs)
                    per_check.append(len(pane.keys) - before)
                    return outcome

                logged = len(self.log())
                with mock.patch.object(auto_approve, "answer", counted):
                    code, out = self.wait(pane)
                self.assertEqual(code, 0, out)
                self.assertEqual(pressed_on, [first, second])
                self.assertEqual(per_check, [1, 1])
                cards = [auto_approve.parse_card(text) for text in (first, second)]
                self.assertEqual([(e["kind"], e["request"]) for e in self.log()[logged:]],
                                 [(card["kind"], card["request"]) for card in cards])

    def test_the_same_card_with_a_taller_or_shorter_footer_gets_two_presses_then_exit_4(self):
        self.switch_on()
        # Each read is the last lines of the pane. When the footer below the hint grows by one row, the read loses
        # its top line; when the footer shrinks by one row, the read gains one line of the history at its top.
        lines = screen("mcp.txt").split("\n")
        hint = max(i for i, line in enumerate(lines) if line.strip().startswith(auto_approve.HINT))
        body, footer = lines[:hint + 1], lines[hint + 1:]
        first = "\n".join(lines)
        taller = "\n".join(body[1:] + footer[:3] + ["Antigravity  5h 85%    7d 69%"] + footer[3:])
        shorter = "\n".join(["● Explored 2 files (README.md)"] + body + footer[:1] + footer[2:])
        for name, second in (("one row taller", taller), ("one row shorter", shorter)):
            with self.subTest(footer=name):
                self.assertNotEqual(auto_approve.parse_card(second)["screen"], auto_approve.parse_card(first)["screen"])

                def lost_key(p):  # the key does not take; only the footer changes
                    p.text = second

                pane = FakePane(first, after_press=lost_key)
                logged = len(self.log())
                code, out = self.wait(pane)
                self.assertEqual(code, 4, out)
                self.assertEqual([args[2] for args in pane.keys], ["1", "1"])
                self.assertEqual(len(self.log()) - logged, 2)

    def test_a_read_that_starts_at_the_card_header_gets_no_key_and_exit_4(self):
        self.switch_on()
        # A pane about as tall as the card and its footer: the read holds no line above the header, so the watcher
        # cannot tell this card from the next one and leaves it to the owner.
        lines = screen("mcp.txt").split("\n")
        top = lines.index(auto_approve.CARDS["mcp"]["header"])
        self.assertGreater(top, 0)
        # A wrong press moves the pane on, so the test fails at the timeout of the wait and does not loop.
        pane = FakePane("\n".join(lines[top:]), after_press=lambda p: setattr(p, "status", "working"))
        code, out = self.wait(pane)
        self.assertEqual(code, 4, out)
        self.assertEqual(pane.keys, [])
        self.assertEqual(self.log(), [])

    def test_on_without_the_words_of_the_owner_exits_2_and_writes_no_state(self):
        for words in ([], ["--owner-word", ""], ["--owner-word", "   "]):
            with self.subTest(words=words):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                    auto_approve.main(["on", *words, "--backend", "core", "--space", SPACE])
                self.assertEqual(caught.exception.code, 2)
                self.assertFalse(os.path.exists(auto_approve.state_path("core", SPACE)))
                self.assertFalse(auto_approve.is_on("core", SPACE))


if __name__ == "__main__":
    unittest.main()

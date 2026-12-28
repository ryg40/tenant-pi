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
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
# The same isolation as test_herdr_skill.py, for either order of the test files: _common reads both at import.
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
os.environ.pop("HC_TERMINAL_ID", None)

import _common  # noqa: E402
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
                mock.patch.object(watch, "status_reader",
                                  lambda p, found=None: (lambda: {"agent_status": pane.status, "agent": "agy"},
                                                         lambda: pane.text, "core")), \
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

    def test_a_ledger_wait_presses_no_key_once_its_caller_retires(self):
        """The coordinator can retire during the card. Then the helper check and the retry press no key, and the wait
        ends with exit 4 (blocked), not with the exit 2 of a refused command (a false end in the ledger)."""
        self.switch_on()
        task = {"key": "k" * 16, "space": SPACE, "pane": PANE, "attempt": 1, "watcher": {"pid": 42}}
        row = dict(task, state="sent")
        for when, keys in (("screen", 0), ("key", 1)):  # before the helper check; after the first key
            with self.subTest(retires_at=when):
                retired = []
                pane = FakePane(screen("command.txt"), after_press=lambda p: when == "key" and retired.append(1))

                def caller(*args, **kwargs):
                    role = "retired-coordinator" if retired else "coordinator"
                    return {"backend": "core", "terminal": "t1", "record": {"address": "t1", "state": "live",
                                                                            "labels": {"skill.role": role}}}

                def text(address, lines=60, **kwargs):
                    if when == "screen":
                        retired.append(1)
                    return pane.text

                def get(target, timeout=20):
                    return pane.get(target) if target != "t1" else ("ok", caller()["record"])

                with mock.patch.object(auto_approve, "detect_backend", caller), \
                        mock.patch.object(watch, "ledger_read", lambda space: {"tasks": {task["key"]: row}}), \
                        mock.patch.object(auto_approve, "core_get", get), \
                        mock.patch.object(auto_approve, "core_screen", text), \
                        mock.patch.object(auto_approve, "hc", pane.hc), \
                        contextlib.redirect_stderr(io.StringIO()):
                    outcome, _ = watch.answer(PANE, "core", task)
                self.assertEqual(outcome, "blocked")
                self.assertEqual(len(pane.keys), keys)

    def test_the_helper_checks_the_caller_itself_for_a_claim_only_callback(self):
        """A watcher that started before an update imports the new helper at its first card. Its callback checks only
        its claim. The helper checks the caller itself before each key, with a fresh read of the calling terminal after
        the backend selection, and a refusal gives exit 4 (blocked), not the exit 2 of a refused command."""
        self.switch_on()
        for when, keys in (("screen", 0), ("key", 1), ("selection", 0)):
            with self.subTest(retires_at=when):
                retired = []
                pane = FakePane(screen("command.txt"), after_press=lambda p: when == "key" and retired.append(1))

                def record(role):
                    return {"address": "t1", "state": "live", "created_ms": 7, "labels": {"skill.role": role}}

                def selection(*args, timeout=30):  # `hc get t1` of the backend selection; its walk of the parents
                    found = dict(record("retired-coordinator" if retired else "coordinator"), pid=os.getpid())
                    if when == "selection":
                        retired.append(1)  # retires after this read, during the rest of the selection
                    return 0, found, ""

                def get(target, timeout=20):
                    if target != "t1":
                        return pane.get(target)
                    return "ok", record("retired-coordinator" if retired else "coordinator")

                def text(address, lines=60, **kwargs):
                    if when == "screen":
                        retired.append(1)
                    return pane.text

                with mock.patch.dict(os.environ, {"HC_TERMINAL_ID": "t1", "HERDR_ENV": "0"}), \
                        mock.patch.object(_common, "hc", selection), \
                        mock.patch.object(auto_approve, "core_get", get), \
                        mock.patch.object(auto_approve, "core_screen", text), \
                        mock.patch.object(auto_approve, "hc", pane.hc), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    outcome, _ = auto_approve.answer(PANE, "core", may_press=lambda space: True)
                self.assertEqual(outcome, "blocked")
                self.assertEqual(len(pane.keys), keys)

    def test_a_stop_or_a_retirement_during_the_log_setup_gives_no_key(self):
        """The log can open slowly, for example in a slow home folder. A stop of the task or a retirement of the caller
        during that time gives no key, also no first key, and the wait ends with exit 4 (blocked)."""
        self.switch_on()
        task = {"key": "k" * 16, "space": SPACE, "pane": PANE, "attempt": 1, "watcher": {"pid": 42}}
        real_open = open
        for change in ("stop", "retire"):
            with self.subTest(change=change):
                row, role = dict(task, state="sent"), ["coordinator"]
                pane = FakePane(screen("command.txt"))

                def record():
                    return {"address": "t1", "state": "live", "labels": {"skill.role": role[0]}}

                def get(target, timeout=20):
                    return pane.get(target) if target != "t1" else ("ok", record())

                def slow_open(path, *args, **kwargs):
                    if path == auto_approve.log_path():  # the change comes while the log opens
                        if change == "stop":
                            row.update(state="stopped", watcher=None)
                        else:
                            role[0] = "retired-coordinator"
                    return real_open(path, *args, **kwargs)

                with mock.patch.object(auto_approve, "detect_backend",
                                       lambda *a, **k: {"backend": "core", "terminal": "t1", "record": record()}), \
                        mock.patch.object(watch, "ledger_read", lambda space: {"tasks": {task["key"]: row}}), \
                        mock.patch.object(auto_approve, "open", slow_open, create=True), \
                        mock.patch.object(auto_approve, "core_get", get), \
                        mock.patch.object(auto_approve, "core_screen", lambda address, lines=60, **k: pane.text), \
                        mock.patch.object(auto_approve, "hc", pane.hc), \
                        contextlib.redirect_stderr(io.StringIO()):
                    outcome, _ = watch.answer(PANE, "core", task)
                self.assertEqual(outcome, "blocked")
                self.assertEqual(pane.keys, [])

    def test_a_slow_final_read_gives_no_key_on_both_passes(self):
        """A read of the final checks can take seconds, and the task can stop or the caller retire meanwhile. A run of
        the final checks that takes too long is discarded: no key goes out on that pass, the first or the retry,
        also when each run is slow and nothing changed."""
        self.switch_on()
        task = {"key": "k" * 16, "space": SPACE, "pane": PANE, "attempt": 1, "watcher": {"pid": 42}}
        for press in (1, 2):
            for change in ("stop", "retire", "none"):
                with self.subTest(press=press, change=change):
                    row, role, armed, delayed = dict(task, state="sent"), ["coordinator"], [False], []
                    pane = FakePane(screen("command.txt"))  # the card stays after a key: the retry runs

                    def get(target, timeout=20):
                        if target != "t1":
                            return pane.get(target)
                        return "ok", {"address": "t1", "state": "live", "labels": {"skill.role": role[0]}}

                    def ledger(space):
                        armed[0] = len(pane.keys) == press - 1  # the next screen read is a final read of this pass
                        return {"tasks": {task["key"]: row}}

                    def read(address, lines=60, **kwargs):
                        if armed[0] and (change == "none" or not delayed):
                            delayed.append(1)
                            if change == "stop":
                                row.update(state="stopped", watcher=None)
                            elif change == "retire":
                                role[0] = "retired-coordinator"
                            time.sleep(0.03)
                        armed[0] = False
                        return pane.text

                    with mock.patch.object(auto_approve, "FRESH_SECONDS", 0.02), \
                            mock.patch.object(auto_approve, "detect_backend",
                                              lambda *a, **k: {"backend": "core", "terminal": "t1", "record": get("t1")[1]}), \
                            mock.patch.object(watch, "ledger_read", ledger), \
                            mock.patch.object(auto_approve, "core_get", get), \
                            mock.patch.object(auto_approve, "core_screen", read), \
                            mock.patch.object(auto_approve, "hc", pane.hc), \
                            contextlib.redirect_stderr(io.StringIO()):
                        outcome, _ = watch.answer(PANE, "core", task)
                    self.assertTrue(delayed)
                    self.assertEqual(outcome, "blocked")
                    self.assertEqual(len(pane.keys), press - 1)

    def test_the_switch_turned_off_during_a_slow_read_gives_no_key_on_both_passes(self):
        """The owner can run `auto_approve.py off` while a read of the final checks is slow. The checks then run again
        and read the switch again: no key goes out after `off`, on the first key and on the retry, on Herdr 1 and on
        herdr-core, also when the next read of the card is fast and shows the same card."""
        for backend in ("herdr1", "core"):
            for press in (1, 2):
                with self.subTest(backend=backend, press=press):
                    opts = ["--backend", backend, "--space", SPACE]
                    with contextlib.redirect_stdout(io.StringIO()):
                        auto_approve.main(["on", "--owner-word", "yes, approve agy in this space", *opts])
                    pane, done, reads = FakePane(screen("command.txt")), [], []
                    live = {"address": "t1", "state": "live", "created_ms": 3,
                            "labels": {"skill.role": "coordinator"}}

                    def read(*args):  # read 1: the card at the start; read 1 + n: the final read of pass n
                        reads.append(1)
                        if len(reads) == press + 1:
                            done.append(1)  # the owner turns the switch off during this slow, failed read
                            with contextlib.redirect_stdout(io.StringIO()):
                                auto_approve.main(["off", *opts])
                            time.sleep(0.03)
                            return "(screen read failed)"
                        return pane.text  # the next read is fast and shows the same card

                    def press_key(*args):
                        pane.keys.append(auto_approve.is_on(backend, SPACE))
                        return True, ""

                    with mock.patch.object(auto_approve, "FRESH_SECONDS", 0.02), \
                            mock.patch.object(auto_approve, "require_backend",
                                              lambda *a, **k: {"backend": backend, "terminal": "t1", "record": live}), \
                            mock.patch.object(auto_approve, "core_get", lambda *a, **k: ("ok", live)), \
                            mock.patch.object(auto_approve, "pane_facts", lambda *a: {
                                "status": "blocked", "kind": "permission", "harness": "agy", "space": SPACE}), \
                            mock.patch.object(auto_approve, "pane_screen", read), \
                            mock.patch.object(auto_approve, "press_key", press_key), \
                            mock.patch.object(auto_approve, "card_gone", lambda *a: False), \
                            contextlib.redirect_stderr(io.StringIO()):
                        outcome, _ = auto_approve.answer(PANE, backend)
                    self.assertTrue(done)
                    self.assertEqual(outcome, "blocked")
                    self.assertEqual(pane.keys, [True] * (press - 1))

    def test_a_change_of_the_card_during_the_retry_status_read_gives_no_key(self):
        """The final checks of the retry read the status, then the card. When the pane shows another card after the
        status read of the retry, no key goes to it, on Herdr 1 (its key has no guard) and on herdr-core (its key
        checks only the kind of the card)."""
        first, other = screen("command.txt"), screen("mcp.txt")
        for backend in ("herdr1", "core"):
            with self.subTest(backend=backend), contextlib.redirect_stdout(io.StringIO()):
                auto_approve.main(["on", "--owner-word", "yes, approve agy in this space", "--backend", backend,
                                   "--space", SPACE])
                shown, retry, swapped = [], [], []  # shown: for each key, the first card was on the screen
                pane = FakePane(first, after_press=lambda p: shown.append(p.text == first))

                def gone(*args):  # the card stays after the first key: the retry runs
                    retry.append(1)
                    return False

                def status(read):
                    def wrapped(*args, **kwargs):
                        if retry and not swapped:
                            swapped.append(1)
                            pane.text = other  # the next card comes during the status read of the retry
                        return read(*args, **kwargs)
                    return wrapped

                def lookup(*args, timeout=30):  # `hc get t1` of the backend selection
                    if backend == "herdr1":
                        return 1, None, ""  # no core terminal: the selection gives Herdr 1
                    return 0, {"address": "t1", "state": "live", "pid": os.getpid(),
                               "labels": {"skill.role": "coordinator"}}, ""

                @status
                def get(target, timeout=20):
                    if target != "t1":
                        return pane.get(target)
                    return "ok", {"address": "t1", "state": "live", "labels": {"skill.role": "coordinator"}}

                def herdr(*args, timeout=30):
                    if args[:2] == ("agent", "send-keys"):
                        return pane.hc(*args)
                    return 1, None, ""

                @status
                def info(*args, **kwargs):
                    return {"agent": "agy", "agent_status": pane.status, "workspace_id": SPACE}

                env = {"HC_TERMINAL_ID": "t1", "HERDR_ENV": "1" if backend == "herdr1" else "0", "HERDR_PANE_ID": "h1"}
                shell = (0, {"result": {"process_info": {"shell_pid": os.getpid()}}}, "")
                with mock.patch.dict(os.environ, env), \
                        mock.patch.object(_common, "hc", lookup), \
                        mock.patch.object(_common, "_run_json", lambda *a, **k: shell), \
                        mock.patch.object(_common.shutil, "which", lambda *a, **k: "herdr"), \
                        mock.patch.object(auto_approve, "agent_info", info), \
                        mock.patch.object(auto_approve, "screen_tail", lambda *a, **k: pane.text), \
                        mock.patch.object(auto_approve, "herdr", herdr), \
                        mock.patch.object(auto_approve, "core_get", get), \
                        mock.patch.object(auto_approve, "core_screen", lambda address, lines=60, **k: pane.text), \
                        mock.patch.object(auto_approve, "hc", pane.hc), \
                        mock.patch.object(auto_approve, "card_gone", gone), \
                        contextlib.redirect_stderr(io.StringIO()):
                    outcome, _ = auto_approve.answer(PANE, backend)
                self.assertTrue(swapped)
                self.assertEqual(shown, [True])  # one key, on the first card; none on the other card
                self.assertEqual(outcome, "moved")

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

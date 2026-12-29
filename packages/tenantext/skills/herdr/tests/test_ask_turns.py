"""ask.py: a stall on the first turn, a compaction inside a turn, a wait-only run, and the Pi session file on disk.

A fake clock and fake Herdr calls drive each case. No Herdr server is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import datetime
import importlib.util
import io
import itertools
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
# The same isolation as test_herdr_skill.py, for either order of the test files: _common reads both at import.
os.environ.setdefault("HERDR_SKILL_STATE_DIR", tempfile.mkdtemp(prefix="herdr-skill-test-"))
os.environ.setdefault("HERDR_SKILL_RESOURCES", os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "no-machine-file.json"))
# The in-process runs of main() take the Herdr 1 path, also when the tests run in a herdr-core terminal.
os.environ.pop("HC_TERMINAL_ID", None)

spec = importlib.util.spec_from_file_location("ask_turns", os.path.join(SKILL, "scripts", "ask.py"))
ask = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ask)
import _common  # noqa: E402  (the module object that ask.py uses)
from caught_stderr import catch_stderr  # noqa: E402


def entry(role, text):
    return {"type": "message", "message": {"role": role, "content": [{"type": "text", "text": text}]}}


PI_COMPACTION = {"type": "compaction", "id": "c1", "summary": "earlier work", "firstKeptEntryId": "c1"}
CLAUDE_COMPACTION = {"type": "system", "subtype": "compact_boundary", "isSidechain": False}


@contextlib.contextmanager
def failing_reads(path, after, times):
    """The first `times` reads of `path` (None: each one) give `after` lines and then a read error."""
    real, left = open, [times]

    def lines(file):
        with file:
            yield from itertools.islice(file, after)
        raise OSError("a read error")

    def fake(name, *args, **kw):
        file = real(name, *args, **kw)
        if str(name) != path or left[0] == 0:
            return file
        left[0] = left[0] and left[0] - 1
        return contextlib.nullcontext(lines(file))
    with mock.patch.object(_common, "open", fake, create=True):
        yield


class Pane:
    """A fake pane: a transcript file, a status, a clock, and the Herdr calls that ask.py makes."""

    def __init__(self, test, status="idle", lines=()):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-ask-test-")
        test.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "session.jsonl")
        self.write(*lines)
        self.status, self.clock, self.calls, self.events = status, 1000.0, [], []
        self.agent_dirs = []  # no Pi session file on disk unless a test adds an agent directory

    def write(self, *lines):
        with open(self.path, "a", encoding="utf-8") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")

    def at(self, seconds, action):
        """Run `action(pane)` when the clock reaches `seconds` after the start."""
        self.events.append((1000.0 + seconds, action))

    def advance(self, seconds):
        self.clock += seconds
        for event in [e for e in self.events if e[0] <= self.clock]:
            self.events.remove(event)
            event[1](self)

    def info(self, target):
        return {"pane_id": "p-2", "agent": "pi", "agent_status": self.status, "cwd": "/tmp",
                "agent_session": {"kind": "path", "value": self.path}}

    def herdr(self, *args, **kw):
        self.calls.append(args[:2])
        if args[:2] == ("agent", "prompt"):
            return self.on_prompt()
        if args[:2] == ("agent", "wait"):
            # A wait ends at the next event of the pane, or at its timeout.
            limit = self.clock + int(args[args.index("--timeout") + 1]) / 1000
            while self.status == "working" and self.clock < limit:
                self.advance(1)
        return 0, {}, ""

    def on_prompt(self):
        return 0, {}, ""

    def run(self, *argv):
        out = io.StringIO()
        with mock.patch.multiple(ask, require_herdr_env=lambda: None, ensure_layout=lambda quiet: None,
                                 agent_info=self.info, herdr=self.herdr,
                                 screen_tail=lambda target, lines=60: "the screen"), \
                mock.patch.object(ask.time, "time", lambda: self.clock), \
                mock.patch.object(_common, "pi_agent_dirs", lambda: self.agent_dirs), \
                mock.patch.object(ask.time, "sleep", self.advance), \
                mock.patch.object(sys, "argv", ["ask.py", "proj-worker-1", *argv]), \
                mock.patch.dict(os.environ, {"HERDR_PANE_ID": "p-1"}), contextlib.redirect_stdout(out):
            try:
                ask.main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()


def reply_and_idle(text):
    def action(pane):
        pane.write(entry("assistant", text))
        pane.status = "idle"
    return action


class Compaction(unittest.TestCase):
    def check(self, compaction):
        pane = Pane(self, lines=[entry("user", "earlier task"), entry("assistant", "earlier reply")])

        def on_prompt():
            # The turn compacts the context and Pi sets done before the reply.
            pane.write(entry("user", "do the task"), compaction)
            pane.status = "done"
            pane.at(20, reply_and_idle("Status: complete"))
            return 0, {}, ""
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", "do the task", "--timeout", "600")
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)
        self.assertEqual(pane.calls.count(("agent", "prompt")), 1)

    def test_a_pi_compaction_with_done_and_no_reply_waits_for_the_reply(self):
        self.check(PI_COMPACTION)

    def test_a_claude_code_compact_boundary_waits_for_the_reply_too(self):
        self.check(CLAUDE_COMPACTION)

    def test_a_compaction_with_no_reply_waits_until_the_deadline(self):
        pane = Pane(self, lines=[entry("user", "earlier task")])

        def on_prompt():
            pane.write(entry("user", "do the task"), PI_COMPACTION)
            pane.status = "done"
            return 0, {}, ""
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", "do the task", "--timeout", "30")
        self.assertEqual(code, 0)
        self.assertIn(ask.NO_NEW_REPLY_LINE, out)
        self.assertGreaterEqual(pane.clock, 1030)

    def test_a_done_status_with_no_compaction_ends_at_once(self):
        pane = Pane(self, lines=[entry("user", "earlier task")])

        def on_prompt():
            pane.write(entry("user", "do the task"))
            pane.status = "done"
            return 0, {}, ""
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", "do the task", "--timeout", "600")
        self.assertEqual(code, 0)
        self.assertIn(ask.NO_NEW_REPLY_LINE, out)
        self.assertLess(pane.clock, 1010)

    def test_a_pane_with_no_transcript_path_says_so_and_keeps_exit_0(self):
        pane = Pane(self, lines=[entry("assistant", "a reply that ask.py cannot find")])
        pane.info = lambda target: {"pane_id": "p-2", "agent": "pi", "agent_status": "done", "cwd": "/tmp"}
        code, out = pane.run("--text", "do the task", "--timeout", "600")
        self.assertEqual(code, 0)
        self.assertIn(ask.NO_TRANSCRIPT_LINE, out)
        self.assertNotIn(ask.NO_NEW_REPLY_LINE, out)



STALLED = (1, {"error": {"code": "agent_prompt_stalled"}}, "agent_prompt_stalled")


class Stall(unittest.TestCase):
    def test_a_turn_that_starts_after_the_stall_gives_its_reply_and_the_prompt_goes_once(self):
        pane = Pane(self, lines=[entry("user", "earlier task"), entry("assistant", "earlier reply")])

        def on_prompt():
            def start(p):
                p.status = "working"
                p.at(40, reply_and_idle("Status: complete"))
            pane.at(15, start)
            return STALLED
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", "do the task", "--timeout", "600")
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)
        self.assertEqual(pane.calls.count(("agent", "prompt")), 1)

    def test_new_transcript_lines_after_the_stall_count_as_a_started_turn(self):
        pane = Pane(self, lines=[entry("user", "earlier task")])

        def on_prompt():
            pane.at(10, lambda p: p.write(entry("user", "do the task"), entry("assistant", "done fast")))
            return STALLED
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", "do the task", "--timeout", "600")
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("--- reply ---\ndone fast\n"), out)

    def test_no_turn_in_60_seconds_gives_exit_5_and_no_second_prompt(self):
        pane = Pane(self, lines=[entry("user", "earlier task")])
        pane.on_prompt = lambda: STALLED
        code, out = pane.run("--text", "do the task", "--timeout", "600")
        self.assertEqual(code, ask.EXIT["no_turn"])
        self.assertIn("NO TURN STARTED", out)
        self.assertGreaterEqual(pane.clock, 1060)
        self.assertLess(pane.clock, 1100)
        self.assertEqual(pane.calls.count(("agent", "prompt")), 1)

    def test_the_stall_poll_ends_at_the_timeout(self):
        pane = Pane(self, lines=[entry("user", "earlier task")])
        pane.on_prompt = lambda: STALLED
        code, out = pane.run("--text", "do the task", "--timeout", "20")
        self.assertEqual(code, ask.EXIT["no_turn"])
        self.assertLess(pane.clock, 1030)



class NextStep(unittest.TestCase):
    """The table of SKILL.md is short, so ask.py itself must say what to do, and never "send again" for a prompt that
    can be delivered."""

    def test_an_error_after_the_send_never_gets_the_step_for_an_unsent_prompt(self):
        steps = _common.CONTRACT["ask"]["exit"]
        for argv, sent, stop, name, case in (
                (["--text", "x"], False, "error: a bad file", "error", "next"),
                (["--text", "x"], True, ValueError("a fault"), "error", "next_sent"),
                (["--text", "x"], True, SystemExit(2), "usage", "next_sent"),
                (["--wait-only"], False, ValueError("a fault"), "error", "next_wait"),
                (["--wait-only"], False, SystemExit(2), "usage", "next_wait")):
            stop = SystemExit(stop) if isinstance(stop, str) else stop
            err = io.StringIO()
            with self.subTest(argv=argv, stop=stop), mock.patch.object(ask, "main", side_effect=stop), \
                    mock.patch.object(ask, "SENT", sent), mock.patch.object(sys, "argv", ["ask.py", "p-2", *argv]), \
                    catch_stderr(err), self.assertRaises(SystemExit) as caught:
                ask.run()
            self.assertEqual(caught.exception.code, steps[name]["code"])
            self.assertTrue(err.getvalue().endswith(f"next: {steps[name][case]}\n"), err.getvalue())


class WaitOnly(unittest.TestCase):
    def test_a_wait_only_run_sends_no_prompt_and_prints_the_reply_of_the_running_turn(self):
        pane = Pane(self, status="working", lines=[entry("user", "the task"), entry("assistant", "a first step")])
        pane.at(30, reply_and_idle("Status: complete"))
        code, out = pane.run("--wait-only", "--timeout", "600")
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)
        self.assertNotIn(("agent", "prompt"), pane.calls)

    def test_a_wait_only_run_on_a_settled_pane_prints_its_last_reply(self):
        pane = Pane(self, lines=[entry("user", "the task"), entry("assistant", "the last reply")])
        code, out = pane.run("--wait-only")
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("--- reply ---\nthe last reply\n"), out)
        self.assertLess(pane.clock, 1010)

    def test_a_wait_only_run_presents_a_text_as_the_answer_only_when_that_is_proven(self):
        steps = _common.CONTRACT["ask"]["exit"]["reply"]
        old = (entry("user", "the old task"), entry("assistant", "the old answer"))
        error = entry("assistant", "API Error: 529 overloaded")

        def step(pane):
            code, out = pane.run("--wait-only")
            self.assertEqual(code, 0, out)
            return next(line[len("next: "):] for line in out.splitlines() if line.startswith("next: "))

        turn = Pane(self, status="working", lines=[*old, entry("user", "the new task")])
        turn.at(5, reply_and_idle("the new answer"))
        self.assertEqual(step(turn), steps["next"])
        failed = Pane(self, status="working", lines=[*old, entry("user", "the new task")])
        failed.at(5, lambda pane: (pane.write(error), setattr(pane, "status", "idle")))
        stopped = Pane(self, status="working", lines=[*old, entry("user", "the new task")])
        stopped.at(5, lambda pane: setattr(pane, "status", "idle"))
        # The pane works at the start, but its transcript gets nothing: the new prompt never came in.
        works = Pane(self, status="working", lines=old)
        works.at(5, lambda pane: setattr(pane, "status", "idle"))
        # The only text of the turn is older than this wait. The wait saw an API error, no reply.
        step_then_error = Pane(self, status="working", lines=[*old, entry("user", "the new task"),
                                                              entry("assistant", "a first step")])
        step_then_error.at(5, lambda pane: (pane.write(error), setattr(pane, "status", "idle")))
        for name, pane in (("API error", failed), ("no answer", stopped), ("only work", works),
                           ("a first step, then an API error", step_then_error),
                           ("API error before the wait", Pane(self, lines=[*old, entry("user", "the new task"), error])),
                           ("a prompt that never reached the transcript", Pane(self, lines=old))):
            with self.subTest(name):
                self.assertIn(step(pane), (steps["next_unknown"], steps["next_earlier"]))

    def test_a_reply_that_comes_after_the_read_never_certifies_the_older_text(self):
        pane = Pane(self, status="working", lines=[entry("user", "the old task"), entry("assistant", "the old answer"),
                                                   entry("user", "the new task")])
        pane.at(5, lambda pane: setattr(pane, "status", "idle"))
        report = ask.report

        def late_flush(*args):  # between the read of the text and its next step
            pane.write(entry("assistant", "the new answer"))
            report(*args)
        with mock.patch.object(ask, "report", late_flush):
            _, out = pane.run("--wait-only")
        self.assertIn("the old answer", out)
        self.assertIn(f"next: {_common.CONTRACT['ask']['exit']['reply']['next_unknown']}\n", out)

    def test_an_unreadable_transcript_never_counts_as_no_reply_or_as_an_old_one(self):
        steps = _common.CONTRACT["ask"]["exit"]["reply"]
        lines = [entry("user", "the old task"), entry("assistant", "the old answer")]
        pane = Pane(self, lines=lines)
        with failing_reads(pane.path, after=1, times=None):
            code, out = pane.run("--wait-only")
            self.assertEqual(code, 0, out)
            self.assertIn(ask.UNREADABLE_LINE, out)
            self.assertIn(f"next: {steps['next_no_transcript']}\n", out)
            self.assertNotIn("the old answer", out)
            code, out = pane.run("--text", "the new task")
        self.assertEqual(code, ask.EXIT["error"], out)
        self.assertTrue(out.startswith(ask.NOT_SENT), out)
        self.assertNotIn(("agent", "prompt"), pane.calls)

        # One error at the start of the wait: the older lines are not known, so the text is not proven to be new.
        pane = Pane(self, lines=lines)
        with failing_reads(pane.path, after=1, times=1):
            _, out = pane.run("--wait-only")
        self.assertIn(f"next: {steps['next_unknown']}\n", out)

    def test_a_wait_only_run_keeps_the_exit_codes(self):
        pane = Pane(self, status="working", lines=[entry("user", "the task")])
        self.assertEqual(pane.run("--wait-only", "--timeout", "30")[0], ask.EXIT["timeout"])
        blocked = Pane(self, status="blocked", lines=[entry("user", "the task")])
        self.assertEqual(blocked.run("--wait-only")[0], ask.EXIT["blocked"])

    def test_a_wait_only_run_takes_no_prompt(self):
        pane = Pane(self)
        code, _ = pane.run("--wait-only", "--text", "do the task")
        self.assertIn("--wait-only", code)
        self.assertEqual(pane.calls, [])


class WatchRecord(unittest.TestCase):
    def test_a_wait_writes_a_record_that_names_the_target_and_the_end_removes_it(self):
        pane = Pane(self, lines=[entry("user", "earlier task")])
        pane.info = lambda target: dict(Pane.info(pane, target), name="proj-worker-1")
        seen, at_exit = {}, []

        def on_prompt():
            seen["folder"] = folder = _common.watch_dir()
            seen["records"] = []
            for n in os.listdir(folder):
                with open(os.path.join(folder, n)) as f:
                    seen["records"].append(json.load(f))
            pane.write(entry("user", "do the task"), entry("assistant", "Status: complete"))
            return 0, {}, ""
        pane.on_prompt = on_prompt
        with mock.patch.object(_common.atexit, "register", lambda *call: at_exit.append(call)):
            code, _ = pane.run("--text", "do the task")
        self.assertEqual(code, 0)
        self.assertEqual([(r["watcher"], r["target"], r["name"], r["pid"]) for r in seen["records"]],
                         [("p-1", "p-2", "proj/worker1", os.getpid())])
        self.assertNotIn("do the task", json.dumps(seen["records"]))
        for call in at_exit:  # the interpreter runs these when ask.py ends
            call[0](*call[1:])
        self.assertEqual(os.listdir(seen["folder"]), [])


def stamp(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class PiFiles:
    """Pi session files of a pane cwd in a temporary agent directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-pi-disk-")
        self.addCleanup(tmp.cleanup)
        root = os.path.realpath(tmp.name)
        self.agent_dir = os.path.join(root, "agent")
        self.cwd = os.path.join(root, "work.tree-a")
        os.makedirs(self.cwd)
        self.now = time.time()

    def session(self, name, cwd, *entries, started=None):
        folder = os.path.join(self.agent_dir, "sessions", _common.pi_session_dir_name(cwd))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name + ".jsonl")
        header = {"type": "session", "cwd": cwd, "timestamp": stamp(self.now + 1 if started is None else started)}
        with open(path, "w", encoding="utf-8") as f:
            for e in (header,) + entries:
                f.write(json.dumps(e) + "\n")
        return path

    def said(self, role, text, epoch):
        return dict(entry(role, text), timestamp=stamp(epoch))


class PiSessionOnDisk(PiFiles, unittest.TestCase):
    """A Pi pane that Herdr gives no transcript path: the one session file on disk that is certain, or none."""

    def find(self, prompt, since=None):
        return _common.find_pi_session([self.cwd], self.now if since is None else since, prompt, [self.agent_dir])

    def test_the_folder_name_follows_the_rule_of_pi(self):
        self.assertEqual(_common.pi_session_dir_name("/opt/my.app-wt/x"), "--opt-my.app-wt-x--")
        self.assertEqual(_common.pi_session_dir_name("C:\\work\\a"), "--C--work-a--")

    def test_the_file_with_the_prompt_wins_over_another_pane_in_the_same_cwd(self):
        mine = self.session("a", self.cwd, self.said("user", "xyTask one: build the parser", self.now + 1),
                            self.said("assistant", "built", self.now + 5))
        self.session("b", self.cwd, self.said("user", "Task two: test the parser", self.now + 1),
                     self.said("assistant", "tested", self.now + 5))
        self.assertEqual(self.find("Task one:\n build the parser"), (mine, 2))

    def test_two_files_with_the_prompt_or_no_file_with_it_give_none(self):
        for name in ("a", "b"):
            self.session(name, self.cwd, self.said("user", "continue with the next step", self.now + 1))
        self.assertIsNone(self.find("continue with the next step"))
        self.assertIsNone(self.find("another prompt for the pane"))

    def test_a_prompt_from_before_the_send_does_not_count(self):
        self.session("a", self.cwd, self.said("user", "the task of the worker", self.now - 600))
        self.assertIsNone(self.find("the task of the worker"))

    def test_a_cwd_with_the_same_folder_name_is_not_taken(self):
        other = self.cwd.replace("work.tree-a", "work.tree/a")
        self.assertEqual(_common.pi_session_dir_name(other), _common.pi_session_dir_name(self.cwd))
        self.session("a", other, self.said("user", "the task of the worker", self.now + 1))
        self.assertIsNone(self.find("the task of the worker"))

    def test_without_a_prompt_no_file_on_disk_is_taken(self):
        self.session("b", self.cwd, self.said("user", "the task of another pane", self.now + 1))
        self.assertIsNone(_common.pi_disk_session({"pane_id": "p-2", "agent": "pi-bolt", "cwd": self.cwd}))

    def test_a_short_prompt_must_end_the_user_entry_and_a_very_short_one_is_refused(self):
        mine = self.session("a", self.cwd, self.said("user", "xycontinue with the next step", self.now + 1))
        self.session("b", self.cwd, self.said("user", "continue with the next step, then stop", self.now + 1))
        self.assertEqual(self.find("continue with the next step"), (mine, 2))
        self.session("c", self.cwd, self.said("user", "continue", self.now + 1))
        self.assertIsNone(self.find("continue"))

    def test_a_long_prompt_must_be_whole_in_the_user_entry(self):
        head = "word " * 50
        mine = self.session("a", self.cwd, self.said("user", head + "task one", self.now + 1))
        self.session("b", self.cwd, self.said("user", head + "task two", self.now + 1))
        self.assertEqual(self.find(head + "task one"), (mine, 2))

    def test_ask_reads_the_reply_from_the_session_file_and_says_so(self):
        pane = Pane(self)
        pane.agent_dirs = [self.agent_dir]
        pane.info = lambda target: {"pane_id": "p-2", "agent": "pi-bolt", "agent_status": pane.status, "cwd": self.cwd}
        written = []

        def on_prompt():
            written.append(self.session("a", self.cwd, self.said("user", "do the task of the worker", pane.clock + 1),
                                        self.said("assistant", "Status: complete", pane.clock + 2)))
            pane.status = "done"
            return 0, {}, ""
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", "do the task of the worker")
        self.assertEqual(code, 0)
        self.assertIn("note: Herdr gave no transcript path; the reply below is from the Pi session file on disk: "
                      + written[0] + "\n", out)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)


class PiTurnOnDisk(PiFiles, unittest.TestCase):
    """A pane with the old agent name pi-bolt: Herdr stalls and shows idle, so ask.py follows the session file."""

    PROMPT = "do the task of the worker"

    def pane(self):
        pane = Pane(self)
        pane.agent_dirs = [self.agent_dir]
        pane.info = lambda target: {"pane_id": "p-2", "agent": "pi", "agent_status": "idle", "cwd": self.cwd}
        return pane

    def step(self, epoch, final):
        msg = self.said("assistant", "Status: complete" if final else "a first step", epoch)
        msg["message"]["stopReason"] = "stop" if final else "toolUse"
        return msg

    def append(self, path, *entries):
        with open(path, "a", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")

    def test_a_reply_on_disk_after_a_stall_gives_exit_0_and_the_reply(self):
        pane = self.pane()

        def on_prompt():
            def begin(p):
                path = self.session("a", self.cwd, self.said("user", self.PROMPT, p.clock), self.step(p.clock, False))
                p.at(90, lambda q: self.append(path, self.step(q.clock, True), {"type": "custom"}))
            pane.at(5, begin)
            return STALLED
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", self.PROMPT, "--timeout", "600")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)

    def test_a_matched_turn_that_still_works_at_the_deadline_gives_exit_124(self):
        pane = self.pane()

        def on_prompt():
            pane.at(5, lambda p: self.session("a", self.cwd, self.said("user", self.PROMPT, p.clock),
                                              self.step(p.clock, False)))
            return STALLED
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", self.PROMPT, "--timeout", "120")
        self.assertEqual(code, ask.EXIT["timeout"], out)

    def test_no_session_file_with_the_prompt_keeps_exit_5(self):
        pane = self.pane()
        self.session("b", self.cwd, self.said("user", "the task of another pane", pane.clock + 1),
                     self.said("assistant", "the reply of another pane", pane.clock + 2))
        pane.on_prompt = lambda: STALLED
        code, out = pane.run("--text", self.PROMPT, "--timeout", "600")
        self.assertEqual(code, ask.EXIT["no_turn"], out)

    def test_a_failed_attempt_after_a_tool_preamble_is_no_final_reply(self):
        pane = self.pane()

        def on_prompt():
            def begin(p):
                failed = self.said("assistant", "", p.clock)
                failed["message"].update(stopReason="error", errorMessage="overloaded")
                path = self.session("a", self.cwd, self.said("user", self.PROMPT, p.clock), self.step(p.clock, False),
                                    self.said("toolResult", "done", p.clock), failed)
                p.at(30, lambda q: self.append(path, self.step(q.clock, True)))
            pane.at(5, begin)
            return STALLED
        pane.on_prompt = on_prompt
        code, out = pane.run("--text", self.PROMPT, "--timeout", "600")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)

    def saved(self, pane, *entries):
        _common.write_record("p-2", {"pane_id": "p-2", "harness": "pi", "created_at_epoch": 1.0})
        self.addCleanup(_common.remove_record, "p-2")
        path = self.session("a", self.cwd, *entries)
        _common.save_pi_session(pane.info(None), path)
        return path

    def test_a_newer_session_during_a_wait_only_follow_drops_the_old_file(self):
        pane = self.pane()
        path = self.saved(pane, self.step(self.now + 2, False))
        pane.at(5, lambda q: self.session("b", self.cwd, self.said("user", "a task after /new", q.clock),
                                          started=self.now + 5))
        pane.at(10, lambda q: self.append(path, self.said("assistant", "the stale reply", q.clock)))
        _, out = pane.run("--wait-only", "--timeout", "600")
        self.assertNotIn("the stale reply", out)

    def test_a_custom_message_after_a_final_reply_waits_for_the_new_turn(self):
        pane = self.pane()
        path = self.saved(pane, self.said("assistant", "the previous reply", self.now + 2),
                          {"type": "custom_message", "customType": "herdr-task-notification", "content": "go on"})
        pane.at(30, lambda q: self.append(path, self.step(q.clock, True)))
        code, out = pane.run("--wait-only", "--timeout", "600")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)


    def test_a_read_error_before_the_custom_message_never_certifies_the_old_reply(self):
        pane = self.pane()
        path = self.saved(pane)
        custom = {"type": "custom_message", "customType": "herdr-task-notification", "content": "go on"}
        old, new = self.step(self.now + 2, True), self.step(self.now + 3, True)
        old["message"]["content"][0]["text"] = "the old reply"
        pane.at(3, lambda q: self.append(path, old, custom, new))
        real, failed = ask.transcript_rows, []

        def rows(name):  # one error, in the first read that sees the custom_message, just before it
            if not failed and "custom_message" in pathlib.Path(name).read_text():
                failed.append(name)
                with failing_reads(name, after=2, times=1):
                    return real(name)
            return real(name)
        with mock.patch.object(ask, "transcript_rows", rows):
            code, out = pane.run("--wait-only", "--timeout", "600")
        self.assertTrue(failed)
        self.assertEqual(code, 0, out)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)


class SavedPiSession(PiFiles, unittest.TestCase):
    """After a prompt match, a run without a prompt reads the saved file of the same pane and cwd only."""

    def setUp(self):
        super().setUp()
        _common.write_record("p-2", {"pane_id": "p-2", "harness": "pi", "role": "worker", "created_at_epoch": 1.0})
        self.addCleanup(_common.remove_record, "p-2")
        self.info = {"pane_id": "p-2", "agent": "pi-bolt", "agent_status": "idle", "cwd": self.cwd}

    def saved(self):
        path = self.session("a", self.cwd, self.said("user", "do the task of the worker", self.now + 1),
                            self.said("assistant", "Status: complete", self.now + 2))
        _common.save_pi_session(self.info, path)
        return path

    def test_a_wait_only_run_reads_the_file_that_the_prompt_found(self):
        pane = Pane(self)
        pane.agent_dirs = [self.agent_dir]
        pane.info = lambda target: dict(self.info, agent_status=pane.status)

        def on_prompt():
            self.session("a", self.cwd, self.said("user", "do the task of the worker", pane.clock + 1),
                         self.said("assistant", "Status: complete", pane.clock + 2))
            return 0, {}, ""
        pane.on_prompt = on_prompt
        self.assertEqual(pane.run("--text", "do the task of the worker")[0], 0)
        self.session("b", self.cwd, self.said("user", "the task of another pane", pane.clock + 1),
                     self.said("assistant", "the reply of another pane", pane.clock + 2))
        code, out = pane.run("--wait-only")
        self.assertEqual(code, 0)
        self.assertIn(_common.DISK_NOTE, out)
        self.assertTrue(out.endswith("--- reply ---\nStatus: complete\n"), out)

    def test_another_cwd_or_a_missing_file_is_refused(self):
        path = self.saved()
        self.assertEqual(_common.pi_disk_session(self.info), (path, 0))
        other = os.path.join(os.path.dirname(self.cwd), "other")
        os.makedirs(other)
        self.assertIsNone(_common.pi_disk_session(dict(self.info, cwd=other)))
        os.replace(path, path + ".moved")
        self.assertIsNone(_common.pi_disk_session(self.info))

    def test_a_new_record_for_a_reused_pane_id_drops_the_saved_file(self):
        self.saved()
        _common.write_record("p-2", {"pane_id": "p-2", "harness": "pi", "role": "worker", "created_at_epoch": 2.0})
        self.assertIsNone(_common.pi_disk_session(self.info))

    def test_a_later_session_in_the_folder_drops_the_saved_file(self):
        self.saved()
        self.session("c", self.cwd, self.said("assistant", "the reply after /new", self.now + 4), started=self.now + 3)
        self.assertIsNone(_common.pi_disk_session(self.info))


if __name__ == "__main__":
    unittest.main()

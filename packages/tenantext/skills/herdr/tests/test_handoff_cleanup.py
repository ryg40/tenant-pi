"""Disposable handoffs: the end of the caller, a delayed send receipt and pending authority."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

from harness_edition import full_edition
from unittest import mock

import test_core_handoff as fixture
from test_handoff_recovery import snapshot

common, handoff = fixture._common, fixture.handoff


def complete_rows(journal):
    """The rows of the journal up to its last newline: an append in progress is no row yet."""
    data = journal.read_bytes() if journal.exists() else b""
    return [json.loads(line) for line in data.split(b"\n")[:-1] if line]


def wait_observers(key, seconds=15):
    """Wait until no detached cleanup observer runs for `key`: an attempt, or the path of a handoff file. Its argument
    list names both, the file by its real path. Fail when an observer still runs after `seconds`."""
    key = os.path.realpath(key) if os.path.isabs(key) else key
    end = time.monotonic() + seconds
    while True:
        try:
            out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=", "-o", "command="], capture_output=True, text=True,
                                 timeout=10, check=True).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise unittest.SkipTest(f"ps cannot run ({exc}), so the end of the cleanup observer cannot be seen")
        if not any(key in line and "observe_removal" in line for line in out.splitlines()):
            return
        if time.monotonic() >= end:
            raise AssertionError(f"a cleanup observer of attempt {key} still runs after {seconds} seconds")
        time.sleep(0.1)


def word_pairs(line):
    """The adjacent word pairs of a line, so that a check of a command reads each line of the prompt."""
    try:
        words = shlex.split(line)
    except ValueError:  # an unpaired quote in a text line: no command there
        words = line.split()
    return set(zip(words, words[1:]))


def spy_held_sends():
    """Patch handoff.held_sends to keep each return (held, unread, open_now): the decision of each row."""
    returns, real = [], handoff.held_sends

    def spy(*args, **kwargs):
        returns.append(real(*args, **kwargs))
        return returns[-1]
    return mock.patch.object(handoff, "held_sends", spy), returns


class Cleanup(unittest.TestCase):
    def test_an_observer_is_found_through_a_link_and_a_space_in_its_path(self):
        with tempfile.TemporaryDirectory() as root:
            real, link = os.path.join(os.path.realpath(root), "a folder"), os.path.join(root, "link")
            os.mkdir(real)
            os.symlink(real, link)
            path = os.path.join(link, "handoff.md")
            observer = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)  # observe_removal",
                                         os.path.realpath(path), "attempt-1"])
            try:
                for key in (path, "attempt-1"):
                    with self.assertRaises(AssertionError):
                        wait_observers(key, seconds=0)
            finally:
                observer.kill()
                observer.wait()
            wait_observers(path, seconds=0)

    def driver(self):
        case = fixture.CoreHandoff()
        case.setUp()
        self.addCleanup(case.doCleanups)
        fixture.coordinator_record("t1")
        return case, dict(fixture.terminal("t1", role="coordinator"), pid=1234)

    @full_edition
    def test_cleanup_requires_a_terminal_end_and_verified_removal(self):
        for mode, ok, expected in (("live", False, "failed"), ("rm error", True, "failed"), ("gone", True, "removed"),
                                   ("read error", False, "removed")):
            with self.subTest(mode=mode):
                case, old = self.driver()
                root = Path(case.home)
                # The real detached observer sees this service, never the host CLI.
                cli = root / "herdr-core"
                cli.write_text(f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
root = Path(os.environ["HOME"])
if (root / "removed").exists():
    print(json.dumps(dict(error=dict(kind="not_found"))))
    sys.exit(3)
term = json.loads((root / "old").read_bytes())
if (root / "ended").exists():
    term["state"] = "finished"
if sys.argv[1] == "rm":
    if term["state"] != "finished" or os.environ["MODE"] == "rm error":
        sys.exit(1)
    (root / "removed").touch()
print(json.dumps(term))
""")
                cli.chmod(0o700)
                labels = dict(old["labels"], **{"skill.role": handoff.RETIRED_ROLE})
                (root / "old").write_text(json.dumps(dict(old, labels=labels)))

                class Service(fixture.LayoutCore):
                    unread = mode == "read error"  # one short read error of the driver after the kill

                    def __call__(self, *args, timeout=None):
                        if args[0] == "kill" and mode != "live":
                            old["state"] = "finished"
                            (root / "ended").touch()
                        if args[0] == "get" and self.unread and self.did("kill"):
                            self.unread = False
                            self.calls.append(args)
                            return 1, None, "the core is busy"
                        return super().__call__(*args, timeout=timeout)

                with mock.patch.dict(os.environ, PATH=str(root), MODE=mode, HERDR_SKILL_STATE_DIR=common.STATE_DIR), \
                        mock.patch.object(fixture.FakeScripts, "Popen", staticmethod(subprocess.Popen)), \
                        mock.patch.object(handoff, "CLOSE_SECONDS", 1, create=True):
                    code, _ = case.handoff(Service(old))
                journal = root / "handoffs.jsonl"
                key = complete_rows(journal)[0]["attempt"]
                self.addCleanup(wait_observers, key)  # before the cleanup of HOME: the observer writes there
                end = time.monotonic() + 15
                while True:
                    cleanup = [r.get("cleanup") for r in complete_rows(journal)
                               if r.get("attempt") == key and r["status"] == "cleanup"]
                    if cleanup or time.monotonic() >= end:
                        break
                    time.sleep(0.05)
                wait_observers(key)
                cleanup = [r.get("cleanup") for r in complete_rows(journal)
                           if r.get("attempt") == key and r["status"] == "cleanup"]
                self.assertEqual((code == 0, cleanup), (ok, [expected]))
                self.assertEqual((root / "removed").exists(), expected == "removed")

    @full_edition
    def test_held_send_survives_or_gets_a_file_wait_without_replay(self):
        for kind in ("arrives", "uncertain", "never typed"):
            with self.subTest(kind=kind):
                arrives, typed = kind == "arrives", kind != "never typed"
                case, old = self.driver()
                core = fixture.FakeCore(old)
                key, result = "a" * 16, str(Path(case.home) / "waiting result")
                task = dict(key=key, space="sp1", pane="t2", role="worker", name="pending-worker",
                            owner=dict(address="t1", created_ms=old["created_ms"]),
                            state="sent" if typed else "requested", send="sending" if typed else "requested",
                            sent_turn=None, attempt=1 if typed else 0, created_ms=1,
                            deadline=time.time() + 600, result=result, files=common.task_files("sp1", key))
                common.ledger_update("sp1", lambda data: data["tasks"].update({key: task}))
                clock = mock.Mock(wraps=time)
                clock.monotonic.return_value = 0

                def elapsed(seconds):
                    clock.monotonic.return_value += seconds
                    if arrives and not core.did("kill"):
                        common.ledger_update("sp1", lambda data: data["tasks"][key].update(send="sent", sent_turn=3))

                clock.sleep.side_effect = elapsed
                with mock.patch.object(handoff, "time", clock):
                    code, _ = case.handoff(core)
                self.assertEqual(code, 0)
                saved = common.ledger_read("sp1")["tasks"][key]
                prompt = case.sent[-1][1]
                self.assertFalse(core.did("send") or any(pane != "t9" for pane, _ in case.sent))
                self.assertEqual(task["name"] in prompt, not arrives)
                waits = [word_pairs(line) for line in prompt.splitlines()]
                if arrives:
                    self.assertEqual((saved["send"], saved["sent_turn"]), ("sent", 3))
                    self.assertIn("--handoff", prompt)
                elif typed:
                    self.assertTrue(any({("--pane", "t2"), ("--file", result)} <= pairs for pairs in waits))
                    self.assertNotIn("--task " + key, prompt)
                else:  # nothing went in: no wait on the pane, and the ledger keeps the task unsent
                    self.assertFalse(any(("--pane", "t2") in pairs for pairs in waits))
                    self.assertNotIn("--task " + key, prompt)
                    self.assertEqual(saved["send"], "requested")
        with self.subTest(kind="sent just before the retirement"):
            case, old = self.driver()
            key = "c" * 16

            class Late(fixture.FakeCore):
                """A registration passes its last guard check, and its receipt comes, just before the retirement. The
                retirement label is that boundary in the fake core."""

                def __call__(self, *args, timeout=None):
                    if args[:3] == ("label", "t1", f"skill.role={handoff.RETIRED_ROLE}"):
                        common.ledger_update("sp1", lambda data: data["tasks"].update({key: dict(
                            key=key, space="sp1", pane="t2", role="worker", name="late-worker", created_ms=1,
                            owner=dict(address="t1", created_ms=old["created_ms"]), state="sent", send="sent",
                            sent_turn=3, attempt=1, deadline=time.time() + 600, result=None,
                            files=common.task_files("sp1", key))}))
                    return super().__call__(*args, timeout=timeout)

            self.assertEqual(case.handoff(Late(old))[0], 0)
            waits = [word_pairs(line) for line in case.sent[-1][1].splitlines()]
            self.assertTrue(any({("--task", key), ("--wait-only", "--handoff")} <= pairs for pairs in waits))
        with self.subTest(kind="refused by the guard after the snapshot, not an older decision"):
            case, old = self.driver()
            key, ask = "b" * 16, fixture.load("ask.py")
            prompt_file = Path(case.home) / "late prompt"
            prompt_file.write_text("work")
            # A question-first send of the old pane from days before: the old coordinator had its decision.
            # A guard refusal of the old pane from days before (an attempt that was rolled back): no decision of this
            # attempt either.
            days = time.time() - 3 * 86400
            decided = {"7" * 16: 4, "6" * 16: common.CONTRACT["handoff"]["pending_exit"]["ask"]}
            common.ledger_update("sp1", lambda data: data["tasks"].update({row: dict(
                key=row, space="sp1", pane="t3", role="worker", name="decided-worker", created_ms=1,
                owner=dict(address="t1", created_ms=old["created_ms"]), state="blocked", send="not_sent",
                sent_turn=None, attempt=1, registered_at=days, deadline=days + 600, result=None,
                outcome=dict(exit=code, send="not_sent", at=days + 5)) for row, code in decided.items()}))

            class Refused(fixture.FakeCore):
                """A registration passes its last guard check just before the retirement. Its watcher claims the row
                after the snapshot, and the guard of ask.py refuses the send. The retirement label and the removal
                of the candidate tag are those two boundaries in the fake core."""

                def __call__(self, *args, timeout=None):
                    if args[:3] == ("label", "t1", f"skill.role={handoff.RETIRED_ROLE}"):
                        common.ledger_update("sp1", lambda data: data["tasks"].update({key: dict(
                            key=key, space="sp1", pane="t2", role="worker", name="refused-worker", created_ms=1,
                            owner=dict(address="t1", created_ms=old["created_ms"]), state="requested",
                            send="requested", sent_turn=None, attempt=0, deadline=time.time() + 600, result=None)}))
                    reply = super().__call__(*args, timeout=timeout)
                    if args[:3] == ("label", "t9", "skill.handoff="):  # after the commit, before the work prompt
                        common.ledger_update("sp1", lambda data: data["tasks"][key].update(
                            state="sent", send="sending", attempt=1))
                        code, out = case.run_main(ask, self, self.terminals["t1"], [
                            "ask.py", "t2", "--file", str(prompt_file), "--task", key, "--space", "sp1"])
                        # As the watcher of the task: its outcome is dated.
                        outcome = dict(exit=code, send=common.task_send_state(out), at=time.time())
                        common.ledger_update("sp1", lambda data: common.task_apply_outcome(data["tasks"][key], outcome))
                    return reply

            core = Refused(old)
            spy, returns = spy_held_sends()
            with mock.patch.object(handoff, "SEND_WAIT", 0), spy:
                self.assertEqual(case.handoff(core)[0], 0)
            prompt = case.sent[-1][1]
            held, unread, _ = returns[-1]  # the read after the commit, for the work prompt
            self.assertFalse(core.did("send"))
            self.assertEqual(common.ledger_read("sp1")["tasks"][key]["send"], "not_sent")
            # The refused row is held as not sent, with no command; the older decided rows are not held.
            self.assertEqual((sorted(held), (held.get(key) or {}).get("send"), handoff.row_name(key) in unread),
                             ([key], "not_sent", False))
            self.assertIn(key, prompt)
            self.assertFalse(any(row in prompt for row in decided))
            self.assertFalse(any(("--task", key) in word_pairs(line) for line in prompt.splitlines()))
        with self.subTest(kind="rows that the work prompt cannot show"):
            case, old = self.driver()
            row = dict(space="sp1", pane="t2", role="worker", name="worker", created_ms=1, sent_turn=None,
                       owner=dict(address="t1", created_ms=old["created_ms"]), deadline=time.time() + 600,
                       state="sent", send="uncertain", attempt=1)
            extras = (("d" * 16, dict(state="requested", send="requested", attempt=0, files=["bad"])),
                      ("e" * 16, dict(send="sending", deadline=float("inf"))),  # an open wait at the snapshot too
                      ("1" * 16, dict(deadline=10 ** 401)),  # no float can hold it
                      ("2" * 16, dict(name="nul\0name")),  # no process argument can hold it
                      ("3" * 16, dict(name="surrogate\ud800name")),  # no UTF-8 text can hold it
                      # Recorded waits (a sent turn): their watcher reads these fields too.
                      ("4" * 16, dict(send="sent", sent_turn=3, result="nul\0result")),
                      ("5" * 16, dict(send="sent", sent_turn=3, deadline=10 ** 401)),  # rejected by the snapshot
                      # The watcher joins its output file to files.dir: a number there stops it.
                      ("8" * 16, dict(send="sent", sent_turn=3, files=dict(common.task_files("sp1", "8" * 16), dir=42))),
                      ("9" * 16, dict(send="sent", sent_turn=3, files=common.task_files("sp1", "9" * 16))),  # a good one
                      ("f" * 16, {}))  # a good row stays named, with its wait
            rows = {key: {**row, "key": key, "result": str(Path(case.home) / f"result {key}"), **extra}
                    for key, extra in extras}
            common.ledger_update("sp1", lambda data: data["tasks"].update(rows))
            with mock.patch.object(handoff, "SEND_WAIT", 0):
                self.assertEqual(case.handoff(fixture.FakeCore(old))[0], 0)
            prompt = case.sent[-1][1]
            self.assertTrue(all(key in prompt for key in rows))
            self.assertNotIn("\0", prompt)
            waits = [word_pairs(line) for line in prompt.splitlines()]
            commands = {key for key, task in rows.items()
                        if any(("--task", key) in pairs or ("--file", task["result"]) in pairs for pairs in waits)}
            self.assertEqual(commands, {"f" * 16, "9" * 16})  # a row named as unreadable gets no command

    @full_edition
    def test_pending_candidate_cannot_change_settings_send_or_register(self):
        case, old = self.driver()
        root = Path(case.home)
        data = handoff.attempts.begin(case.file, "core", "sp1", "t1", old, "claude", None, time.time())
        handoff.attempts.save(data, "launch")
        me = fixture.terminal("t9", role="coordinator", name="new")
        me["labels"]["skill.handoff"] = data["attempt"]
        fixture.coordinator_record("t9", name="new", owner_pane_id="t1", self=False,
                                   handoff_attempt=data["attempt"], handoff_file=case.file)
        table = root / "config" / "herdr-skill" / "model-table.json"
        table.parent.mkdir(parents=True)
        table.write_bytes((Path(handoff.HERE).parent / "model-table.example.json").read_bytes())
        for script, args, refusal in (
                ("ask", ["t2", "--text", "work"], 2),
                ("role_set", ["--active", "claude", "2"], 2),
                ("free_review", ["record", "--subject", "check", "--skip", "off"], 1),
                ("auto_approve", ["off", "--backend", "core", "--space", "sp1"], 2),
                ("agy_skip", ["off", "--backend", "core", "--space", "sp1"], 2),
                ("watch", ["--register", "--pane", "t2", "--prompt-file", case.file], 5)):
            if not (Path(handoff.HERE) / (script + ".py")).is_file():  # optional switches in the full edition
                continue
            with self.subTest(script=script):
                module = fixture.load(script + ".py")
                core = fixture.FailingCore(me, fixture.terminal("t2", role="worker"),
                                           fail="send", answer=(1, None, "refused"))
                before = snapshot(root)
                with mock.patch.object(module, "detect_backend", lambda: common.detect_backend(), create=True):
                    code, _ = case.run_main(module, core, me, [script + ".py", *args])
                self.assertEqual((code, before == snapshot(root), bool(core.did("send"))), (refusal, True, False))
        with self.subTest(script="ask", successor="committed, attempt folder moved"):
            case, old = self.driver()
            root = Path(case.home)

            class KeepTag(fixture.FailingCore):
                def __call__(self, *args, timeout=None):
                    if args[:3] == ("label", "t9", "skill.handoff="):
                        self.calls.append(args)
                        return 1, None, "label failed"  # the committed successor keeps its tag
                    return super().__call__(*args, timeout=timeout)

            core = KeepTag(old, fixture.terminal("t2", role="worker"), fail="send", answer=(1, None, "refused"))
            self.assertEqual(case.handoff(core)[0], 0)
            new, module = core.terminals["t9"], fixture.load("ask.py")

            def sends():
                count = len(core.did("send"))
                live = lambda data, pane: core.terminals[pane] if core.terminals[pane]["state"] == "live" else None
                with mock.patch.object(handoff.attempts, "observe", live):
                    case.run_main(module, core, new, ["ask.py", "t2", "--text", "work"])
                return len(core.did("send")) > count

            self.assertTrue(sends())
            archive = root / "archive"
            archive.mkdir()  # the owner's word "archive" moves the session folder
            attempt = common.read_record("t9")["handoff_attempt"]
            for path in (handoff.attempts.attempt_path(case.file, attempt).parent,
                         handoff.attempts.journal_path(case.file)):
                path.rename(archive / path.name)
            self.assertTrue(sends())

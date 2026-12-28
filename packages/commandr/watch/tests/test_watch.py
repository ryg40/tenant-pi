"""The watch of the spaces, with a stand-in for hc and a clock that the tests move."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fleet
import readers
import watch

START = readers.epoch("2026-01-31T23:00:00Z")
MINUTE = 60
COUNTS_SLEEP = time.CLOCK_MONOTONIC if sys.platform == "darwin" else time.CLOCK_BOOTTIME
RUN, LOCAL_SESSIONS = readers.run, readers.local_sessions


class World(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config = {**readers.DEFAULTS, "machines": ["far"], "quotaFolder": str(self.base / "quota"),
                       "state": str(self.base / "watch.json")}
        (self.base / "quota").mkdir()
        self.agent, self.sessions = "pi", []
        self.now, self.panes, self.down, self.broken, self.after = START, {}, set(), set(), {}
        self.set_clock, self.free, self.told, report = 0, 900e9, [], watch.report
        self.enterContext(patch.object(watch, "report", lambda step: self.told.extend(step.events) or report(step)))
        self.enterContext(patch.object(readers.shutil, "disk_usage", lambda path: SimpleNamespace(free=self.free)))
        self.enterContext(patch.object(time, "time", lambda: self.now + self.set_clock))
        self.asleep = 0  # seconds that this computer slept: only the clocks that count them go on
        self.enterContext(patch.object(time, "monotonic", lambda: self.now - self.asleep))
        self.enterContext(patch.object(time, "clock_gettime", lambda which: self.now if which == COUNTS_SLEEP else 0))
        self.enterContext(patch.dict(os.environ, HOME=str(self.base), XDG_CONFIG_HOME="", PI_FOOTER_PROFILE=str(self.base)))
        self.enterContext(patch.object(time, "sleep", self.sleep))
        self.enterContext(patch.object(readers, "run", self.run_hc))
        self.enterContext(patch.object(readers, "local_sessions", lambda: {"sessions": self.sessions, "unknown": None}))

    def sleep(self, seconds):
        self.now += seconds
        for at in sorted(self.after):
            if at <= self.now:
                self.after.pop(at)()

    def pane(self, address, space="sp1", role="coordinator", status="working", folder="/work/one"):
        self.panes[address] = {"space": space, "role": role, "status": status, "cwd": folder, "since": self.now}

    def run_hc(self, argv, timeout=30, stdin=None, good=(0,)):
        if argv[1] == "ls":
            if "local" in self.down:
                return None, "failed (exit 1)"
            rows = [{"address": address, "agent": self.agent, "state": "live", "cwd": pane["cwd"], "name": "PRIVATE NAME"}
                    for address, pane in self.panes.items() if readers.machine_of(address) not in self.down]
            state = "unreachable" if "far" in self.down else "connected"
            machines = [{"name": "far", "state": state, "why": "PRIVATE ROUTE"}]
            return json.dumps({"machines": machines, "terminals": rows}), None
        if argv[1] == "get":
            pane = self.panes[argv[2]]
            if argv[2] in self.broken:
                return None, "failed (exit 1)"
            return json.dumps({"state": "live", "status_ms": pane["since"] * 1000,
                               "status": pane["status"] and {"state": pane["status"], "msg": "PRIVATE WORDS"},
                               "labels": {"herdr.space": pane["space"], "skill.role": pane["role"]}}), None
        return "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/x 9 9 900000000 1% /home\n", None

    def watch(self, minutes, **options):
        """Run a watch, and give its exit code and what it printed. `told` has its events; `after` changes the world."""
        self.told.clear()
        with redirect_stdout(io.StringIO()) as output:
            code = watch.watch(self.config, self.config["state"], most=minutes * MINUTE, **options)
        return code, output.getvalue()

    def events(self, minutes, **options):
        self.watch(minutes, **options)
        return list(self.told)

    def quota(self, name, data):
        (self.base / "quota" / name).write_text(data if isinstance(data, str) else json.dumps(data))


class WatchTests(World):
    def test_a_machine_that_does_not_answer_hides_nothing_and_counts_as_nothing(self):
        self.pane("t1")
        self.pane("far/t2", "sp2", status="blocked")
        self.assertEqual(self.watch(5)[0], watch.NO_EVENT)
        read = readers.iso(self.now)
        self.down.add("far")
        code, text = self.watch(60)
        event, = self.told
        self.assertIn("machine far", event)
        self.assertIn("far/t2", text)
        # Nothing else happens there, also after hours: no lost coordinator, no closed or older question.
        code, text = self.watch(300)
        self.assertEqual((code, self.told), (watch.NO_EVENT, []))
        with patch.object(time, "time", lambda: self.now):
            found = fleet.gather(self.config)
        self.assertEqual(set(found["spaces"]), {"sp1", "sp2"})
        self.assertEqual(found["spaces"]["sp1"]["doubt"], {"far": "not connected"})  # It can have more panes there.
        self.assertEqual((found["spaces"]["sp2"]["read_at"], found["spaces"]["sp2"]["coordinators"]), (read, ["far/t2"]))
        self.assertTrue(found["spaces"]["sp2"]["unknown"])
        self.assertIsNone(found["disks"]["far"]["value"])
        self.assertIn("far/t2", fleet.text(found, self.config, self.now))
        # It answers again: its spaces are not new. The question is old enough now.
        self.down.clear()
        code, text = self.watch(60)
        event, = self.told
        self.assertIn("question open", event)
        # The same holds when hc gives no list at all.
        self.down.add("local")
        code, text = self.watch(60)
        self.assertEqual(len(self.told), 1)
        self.assertEqual(set(fleet.gather(self.config)["spaces"]), {"sp1", "sp2"})

    def test_a_lost_coordinator_counts_only_while_its_machine_answers(self):
        self.pane("far/t2", "sp2")
        self.watch(1)
        self.panes.clear()
        self.after = {self.now + 2 * MINUTE: lambda: self.down.add("far"), self.now + 60 * MINUTE: self.down.clear}
        self.config["mayBeOff"] = ["far"]
        begin = self.now
        code, text = self.watch(120)
        event, = self.told
        self.assertIn("far/t2 -> none", event)
        self.assertGreaterEqual(self.now, begin + 60 * MINUTE)
        # A machine that may be off holds back no absence, except of a space that was last seen there.
        self.pane("far/t2", "sp2")
        self.watch(1)
        self.down.add("far")
        event, = self.events(60, moving=["sp2", "sp9"])
        self.assertIn("sp9", event)

    def test_the_first_coordinator_is_told_after_a_failed_reading_too(self):
        self.pane("t1")
        self.pane("far/t9", "sp9")
        self.broken.add("t1")
        self.down.add("far")
        self.after = {self.now + MINUTE: self.broken.clear, self.now + 2 * MINUTE: self.down.clear}
        self.assertEqual(self.events(10), [])  # They were there before the first complete look.
        self.pane("t2", "sp2")
        self.broken.add("t2")
        self.after = {self.now + MINUTE: self.broken.clear}
        event, = self.events(10)
        self.assertIn("[sp2]", event)

    def test_fleet_gives_nothing_as_absent_that_it_could_not_read(self):
        def look():
            found = fleet.gather(self.config)
            return found, fleet.text(found, self.config, self.now).split("SPACES")

        self.agent, self.sessions = "claude-code", [{"terminal": "t1", "account": None, "tokens": 9000, "unknown": None}]
        self.pane("t1", role="worker")
        self.pane("t2")
        self.broken.add("t2")
        found, (_, spaces) = look()
        space = found["spaces"]["sp1"]
        self.assertEqual((space["panes"], space["coordinators"], set(space["doubt"])), (["t1"], [], {"t2"}))
        self.assertTrue(space["unknown"])
        self.assertNotIn("coordinator none", spaces)
        self.down.add("local")  # No list, and no earlier look: the session still names its terminal.
        found, (sizes, _) = look()
        row, = found["sizes"]
        self.assertEqual((row["pane"], row["tokens"]["value"], set(row["doubt"])), ("t1", 9000, {"local"}))
        self.assertNotIn("no space", sizes)
        self.down.clear()
        self.panes = {}
        self.assertEqual([(row["pane"], row["doubt"]) for row in look()[0]["sizes"]], [(None, {})])
        self.pane("t3", None)
        self.watch(1)
        self.broken.add("t3")
        _, (_, spaces) = look()
        self.assertNotIn("  none", spaces.splitlines())
        self.assertIn("t3", spaces)

    def test_a_wait_asks_only_its_machine_and_ends_in_time(self):
        def slow(argv, timeout=30, stdin=None, *_):
            asked.append(argv)
            self.now += min(timeout, 10) if argv[1] == wait_at else 0
            return (None, "no answer in time") if argv[1] == wait_at and timeout < 10 else self.run_hc(argv)

        self.agent, self.sessions = "claude-code", [{"terminal": "t1", "account": None, "tokens": 9000, "unknown": None}]
        self.pane("t1")
        self.pane("far/t2", "sp2")
        self.assertEqual(self.watch(1)[0], watch.NO_EVENT)
        for target, wait_at, code in (("t1", "exec", fleet.REACHED), ("sp1", "exec", fleet.REACHED),
                                      ("t1", "ls", watch.NO_EVENT), ("t1", "get", watch.NO_EVENT),
                                      ("sp1", "get", watch.NO_EVENT), ("far/t2", "exec", watch.NO_EVENT)):
            with self.subTest(target=target, slow=wait_at), patch.object(readers, "run", slow), \
                    redirect_stdout(io.StringIO()):
                asked, begin = [], self.now
                self.assertEqual(fleet.wait_size(self.config, target, 5000, 5), code)
                self.assertLessEqual(self.now, begin + 5)
                self.assertFalse(target == "t1" and any("far" in argv or "far/t2" in argv for argv in asked))

    def test_two_spaces_with_one_folder_stay_two(self):
        self.pane("t1", "sp1")
        self.pane("t2", "sp2")
        self.watch(1)
        self.assertEqual(len(fleet.gather(self.config)["spaces"]), 2)
        del self.panes["t1"], self.panes["t2"]
        self.pane("t3", "sp1")  # A handoff is no event.
        event, = self.events(10)
        self.assertIn("[sp2]", event)
        # A name that two spaces share chooses neither: only a key does.
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            watch.main(["--moving", "work one"])

    def test_a_restart_after_an_event_loses_no_time(self):
        self.pane("t1", "sp1", status="done")
        self.pane("t2", "sp2", role="worker")
        begin = self.now
        self.after = {begin + 10 * MINUTE: lambda: self.pane("t3", "sp2")}
        code, text = self.watch(60, moving=["sp1"])
        self.assertIn("sp2", "".join(self.told))
        self.now += 5 * MINUTE  # Nobody watches for a while.
        code, text = self.watch(60, moving=["sp1"])
        event, = self.told
        self.assertIn("no pane works", event)
        self.assertAlmostEqual(self.now, begin + 25 * MINUTE, delta=2 * watch.LOOK)
        # Told one time, not at each start.
        self.assertEqual(self.watch(60, moving=["sp1"])[0], watch.NO_EVENT)

    def test_a_question_in_a_task_pane_is_told_without_its_text(self):
        self.pane("t2", "sp2", role="worker", status="blocked")
        code, text = self.watch(60)
        event, = self.told
        self.assertIn("t2", event)
        self.assertAlmostEqual(self.now, START + 10 * MINUTE, delta=2 * watch.LOOK)
        self.assertNotIn("PRIVATE", text + Path(self.config["state"]).read_text())

    def test_a_pane_that_cannot_be_read_is_told_and_keeps_its_space(self):
        self.pane("t1")
        self.watch(1)
        self.broken.add("t1")
        event, = self.events(60)
        self.assertIn("t1 cannot be read", event)
        self.assertEqual(self.watch(60)[0], watch.NO_EVENT)

    def test_a_size_step_is_told_once_and_a_failed_reading_is_no_size(self):
        self.pane("t1")
        size = {"terminal": "t1", "account": "claude", "tokens": 300000, "unknown": None}
        self.agent, self.sessions = "claude-code", [size]
        self.assertIn("SIZE", self.events(60)[0])
        size.update(tokens=None, unknown="cannot be read")
        event, = self.events(60)
        self.assertIn("no size", event)
        size.update(tokens=310000)
        self.assertEqual(self.watch(10)[0], watch.NO_EVENT)
        size.update(tokens=331000)
        self.assertIn("SIZE", self.events(10)[0])

    def test_a_reply_of_another_form_is_a_failure_and_none_of_its_text_comes_out(self):
        row = {"address": "t1", "agent": "pi", "state": "live"}
        good = {"state": "live", "status": {"state": "done"}, "status_ms": 1, "labels": {"herdr.space": "sp1"}}
        replies = {}

        def program(argv, **options):
            code, text = replies[argv[1]]
            text = text if isinstance(text, str) else json.dumps(text)
            return subprocess.CompletedProcess(argv, code, *(("", text) if code else (text, "")))

        def look(ls, get):
            replies.update(ls=ls, get=get)
            found = readers.look(self.config, None, self.now)
            self.assertNotIn("PRIVATE", json.dumps(found))
            return found

        with patch.object(readers, "run", RUN), patch.object(subprocess, "run", program):
            for reply in ((1, "PRIVATE"), (0, ""), (0, "[]"), (0, {}),
                          (0, {"terminals": [{**row, "address": "PRIVATE WORDS"}]}),
                          (0, {"terminals": [{**row, "state": "PRIVATE"}]}),
                          (0, {"terminals": [{"address": "t1", "agent": "pi"}]}),
                          (0, {"terminals": [{"address": "t1", "state": "live"}]}),
                          (0, {"terminals": [row, {**row, "agent": "bash"}]}),
                          (0, {"terminals": [row], "machines": [{"name": "far", "state": "PRIVATE"}]})):
                with self.subTest(ls=reply):
                    found = look(reply, (0, good))
                    self.assertTrue(all(reading["unknown"] for reading in found["machines"].values()))
            for reply in ((1, {"msg": "PRIVATE"}), (0, ""), (0, {"msg": "PRIVATE"}),
                          (0, {**good, "status": {"state": "blocked"}, "status_ms": (self.now + 3600) * 1000}),
                          (0, {**good, "status": {"state": "blocked"}, "status_ms": "PRIVATE"}),
                          (0, {**good, "status": {"state": "PRIVATE"}}), (0, {**good, "state": "PRIVATE"}),
                          (0, {**good, "labels": {"herdr.space": 0}}),
                          (0, {**good, "labels": {"herdr.space": "PRIVATE WORDS"}}), (0, {**good, "labels": None})):
                with self.subTest(get=reply):
                    self.assertTrue(look((0, {"terminals": [row]}), reply)["panes"]["t1"]["unknown"])
            gone = {"error": {"kind": "not_found", "message": "PRIVATE"}}
            for ls, get, panes in (((0, {"terminals": [row]}), (3, gone), 0), ((0, {"terminals": []}), (0, good), 0),
                                   ((0, {"terminals": [{**row, "state": "finished"}]}), (0, good), 0),
                                   ((0, {"terminals": [row]}), (0, {**good, "state": "finished"}), 0),
                                   ((0, {"terminals": [{**row, "name": "PRIVATE"}]}), (0, good), 1)):
                found = look(ls, get)
                self.assertEqual((found["machines"]["local"]["unknown"], len(found["panes"])), (None, panes))

    def test_a_coordinator_that_can_be_in_an_unread_pane_is_neither_lost_nor_new(self):
        def wait(target, tokens):
            with redirect_stdout(io.StringIO()):
                return fleet.wait_size(self.config, target, tokens, 3600)

        self.agent, self.sessions = "claude-code", [{"terminal": "t1", "account": None, "tokens": 9000, "unknown": None}]
        self.pane("t1")
        self.watch(1)
        self.broken.add("t1")
        self.assertEqual([wait("sp1", 5000), wait("t1", 5000)], [fleet.NO_READING, fleet.REACHED])
        self.broken.clear()
        self.assertEqual(wait("sp1", 5000), fleet.REACHED)
        del self.panes["t1"]
        self.pane("t2")
        self.pane("t3", "sp3")
        self.broken |= {"t2", "t3"}
        told = self.events(60, moving=["sp9"])  # Neither a loss nor "no such space".
        self.assertEqual({event.partition(" ")[0] for event in told}, {"t2", "t3"})
        self.assertEqual([wait("sp1", 5000), wait("t9", 5000)], [fleet.NO_READING] * 2)
        self.broken.clear()
        event, = self.events(10)  # A handoff in sp1, and a new space.
        self.assertIn("[sp3]", event)
        self.assertEqual(wait("sp9", 5000), fleet.NOTHING)

    def test_a_question_without_a_status_is_not_told_again(self):
        self.pane("t1", status="blocked")
        self.assertEqual(len(self.events(60)), 1)
        self.panes["t1"]["status"] = None
        self.watch(1)
        self.panes["t1"]["status"] = "blocked"
        self.assertEqual(self.events(30), [])

    def test_a_sleep_of_this_computer_counts_for_a_question(self):
        self.pane("t1", status="blocked")
        begin, hours = self.now, 8 * 60

        def sleep():
            self.now += hours * MINUTE
            self.asleep += hours * MINUTE

        self.after = {begin + 2 * MINUTE: sleep}
        code, text = self.watch(9 * 60)
        event, = self.told
        self.assertIn("8 h 2 min", event)
        self.assertLess(self.now - begin, (hours + 4) * MINUTE)

    def test_a_clock_that_is_set_and_a_pause_of_moving_change_no_timer(self):
        for jump in (3600, -3600):
            with self.subTest(jump):
                self.panes, self.set_clock = {}, 0
                Path(self.config["state"]).unlink(missing_ok=True)
                self.pane("t1", status="done")
                begin = self.now
                self.after = {begin + 5 * MINUTE: lambda: setattr(self, "set_clock", jump)}
                self.assertEqual(len(self.events(60, moving=["sp1"])), 1)
                self.assertAlmostEqual(self.now, begin + 25 * MINUTE, delta=2 * watch.LOOK)
        self.panes["t1"]["status"] = "working"
        self.watch(1, moving=["sp1"])
        self.panes["t1"]["status"] = "done"
        self.watch(5, moving=["sp1"])
        self.panes["t1"]["status"] = "working"
        self.watch(30)  # Nobody asks for this space, and it works.
        self.panes["t1"]["status"] = "done"
        self.assertEqual(self.events(20, moving=["sp1"]), [])

    def test_missing_sizes_are_shown_and_no_reader_is_no_failure(self):
        self.pane("t1")
        self.config["size"] = 1000  # Below `sizeStep`: no size is too small for the list.
        self.assertEqual(self.events(60), [])
        self.agent = "claude-code"
        with patch.object(readers, "local_sessions", lambda: {"sessions": [], "unknown": readers.NOT_SUPPORTED}):
            self.assertEqual(self.events(60), [])
        with patch.object(readers, "local_sessions", lambda: {"sessions": [], "unknown": "cannot be read"}):
            code, text = self.watch(60)
            self.assertIn("no size", self.told[0])
            self.assertIn("t1: cannot be read", text)
        # Only a machine that never answered: no space is known, and that is not "none".
        self.panes.clear()
        self.down.add("far")
        found = fleet.gather({**self.config, "state": str(self.base / "none")})
        self.assertNotIn("  none", fleet.text(found, self.config, self.now).splitlines())

    def test_a_little_space_is_told_before_it_is_rounded(self):
        self.free = 19.999e9
        self.assertEqual(len(self.events(1)), 1)

    def test_a_file_that_another_program_put_there_during_a_watch_stays(self):
        path = Path(self.config["state"])
        for there_before in (False, True):
            with self.subTest(there_before):
                path.unlink(missing_ok=True)
                if there_before:
                    self.watch(1)

                def put():
                    path.unlink(missing_ok=True)
                    path.write_text("notes of someone")

                self.after = {self.now + MINUTE: put}
                with self.assertRaises(readers.BadInput):
                    self.watch(5)
                self.assertEqual(path.read_text(), "notes of someone")
                self.assertEqual(list(self.base.glob("tmp*")), [])
        path.unlink()
        # The same between the look at the empty place and the write.
        with patch.object(watch, "present", lambda name: None), self.assertRaises(readers.BadInput):
            path.write_text("notes of someone")
            watch.save(str(path), {}, None)
        self.assertEqual(path.read_text(), "notes of someone")

    def test_a_foreign_state_file_and_a_second_watch_stop_before_a_write(self):
        path = Path(self.config["state"])
        for content in ("notes of someone", '{"v": 1}', '{"kind": "commandr-watch", "v": 2}',
                        '{"kind": "commandr-watch", "v": 1}'):
            path.write_text(content)
            with self.assertRaises(readers.BadInput):
                self.watch(1)
            self.assertEqual(path.read_text(), content)
        # `--state` names a file of another command, there or not yet, or something else: no lock is made beside it.
        store, other = self.base / "store", self.base / "other.json"
        store.mkdir()
        (store / "requests.json").write_text("{}")
        other.write_text("notes of someone")
        with patch.dict(os.environ, _COMMANDR_STORE=str(store)), redirect_stderr(io.StringIO()):
            for state in (store / "requests.json", store / "pass", self.base / ".config/herdr-skill/orders.jsonl", other):
                self.assertEqual(watch.main(["--state", str(state), "--max", "1"]), watch.BAD_INPUT, state)
            self.assertEqual(sorted(os.listdir(store)) + [one.name for one in self.base.glob("other*")], ["requests.json", "other.json"])
        with watch.locked(str(path)), self.assertRaises(readers.BadInput), watch.locked(str(path)):
            pass

    def test_a_look_at_one_terminal_says_nothing_of_the_others(self):
        self.pane("t1")
        self.pane("t2", "sp2")
        seen = readers.look(self.config, target="t1")
        self.assertEqual(readers.find(seen, address="t1"), {"panes": ["t1"], "doubt": {}})
        for asked in ({"address": "t2"}, {"key": "sp1"}, {"key": "sp2"}):
            self.assertTrue(readers.find(seen, **asked)["doubt"], asked)

    def test_a_time_mark_needs_its_date_and_holds_over_midnight(self):
        for text in ("03:00", "2026-02-01T03:00", "tomorrow"):
            with self.subTest(text), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                watch.main(["--until", text])
        until = watch.moment("2026-02-01T00:30Z")
        code, text = self.watch(300, until=until)
        self.assertEqual(code, 0)
        self.assertAlmostEqual(self.now, until, delta=watch.LOOK)


class SessionTests(unittest.TestCase):
    def test_a_broken_last_reply_gives_no_size_and_no_file_blocks(self):
        def reply(**usage):
            counts = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 1000, **usage}
            return json.dumps({"type": "assistant", "message": {"model": "m", "usage": counts}}) + "\n"

        with tempfile.TemporaryDirectory() as base:
            path = Path(base, "session.jsonl")
            empty = json.dumps({"type": "assistant", "message": {"model": "m", "usage": {}}}) + "\n"
            for text, value in ((reply(), 1003), (reply() + reply()[:60], 1003),
                                (reply() + reply(cache_read_input_tokens="9"), None),
                                (reply() + reply(cache_creation_input_tokens=None), None), (reply() + empty, None),
                                (reply() + reply()[:60] + "\n", None), ("", None),
                                (reply() + '{"type":"system","subtype":"compact_boundary"}\n', None)):
                path.write_text(text)
                tokens, cause = readers.context(path)
                self.assertEqual((tokens, cause is None), (value, value is not None), text)
            path.write_text(reply() + json.dumps({"text": "x" * (5 << 20)}) + "\n")  # The reply is before the first block.
            self.assertEqual(readers.context(path), (1003, None))
            fifo = Path(base, "fifo")
            os.mkfifo(fifo)
            code = "import sys, readers; sys.exit(readers.context(sys.argv[1]) != (None, 'cannot be read'))"
            done = subprocess.run((sys.executable, "-B", "-c", code, fifo), cwd=Path(readers.__file__).parent, timeout=20)
            self.assertEqual(done.returncode, 0)

    @unittest.skipUnless(os.path.isdir("/proc/self"), "needs /proc")
    def test_a_list_of_sessions_that_failed_is_not_an_empty_one(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            self.assertEqual(LOCAL_SESSIONS(), {"sessions": [], "unknown": None})
            folder = Path(home, ".claude/sessions")
            folder.mkdir(parents=True)
            Path(folder, "1.json").write_text("{torn")
            self.assertEqual(LOCAL_SESSIONS(), {"sessions": [], "unknown": "wrong form"})
            # Without a pane of Claude Code the list is made too, and a session outside the panes has its row.
            one = {"terminal": None, "account": None, "tokens": 7, "unknown": None}
            seen = {"machines": {"local": readers.known("connected", START)}, "panes": {}}
            with patch.object(readers, "local_sessions", lambda: {"sessions": [one], "unknown": None}):
                self.assertEqual(len(readers.sizes(seen, readers.scans(seen))), 1)


class QuotaTests(World):
    def rows(self):
        return {(row["account"], row["window"]): row for row in readers.quotas(self.config)}

    def limits(self, left, resets, at=None):
        self.quota("rate-limits-1.json", {"at": (at or self.now) * 1000, "limits": {
            "five_hour": {"used_percentage": 100 - left, "resets_at": resets}}})
        return self.rows()["claude1", "5h"]

    def test_the_pace_holds_over_midnight_and_begins_again_after_a_reset(self):
        ends, samples = readers.epoch("2026-02-01T02:00:00Z"), []
        self.now = readers.epoch("2026-01-31T23:30:00Z")
        samples = readers.remember(samples, self.limits(60, ends), self.config)
        self.now += 60 * MINUTE
        samples = readers.remember(samples, self.limits(50, ends), self.config)
        found = readers.pace(samples, self.limits(50, ends))
        self.assertEqual((found["use"], found["over_minutes"], found["unknown"]), (10, 60, None))
        self.assertAlmostEqual(found["lasts"], 50 / 1.5)
        # After the end of the window its last reading says nothing.
        self.now = ends + MINUTE
        row = self.limits(50, ends, at=ends - 10 * MINUTE)
        self.assertIsNone(row["left"]["value"])
        self.assertEqual(row["left"]["last"]["value"], 50)
        self.assertEqual([readers.pace(samples, row)[name] for name in ("use", "lasts")], [None, None])
        # The end keeps its fraction: a reading from before it is not of a new window.
        half = self.limits(50, ends + 5 * 3600 + 0.9)["resets_at"]
        self.assertEqual(readers.epoch(half), ends + 5 * 3600 + 0.9)
        # The new window never mixes with the old one, also when less is left than before.
        self.now += 5 * MINUTE
        ends += 5 * 3600
        for left, use in ((40, None), (30, 20), (35, None), (30, 10)):  # A rise begins a new series.
            samples = readers.remember(samples, self.limits(left, ends), self.config)
            self.assertEqual(readers.pace(samples, self.limits(left, ends))["use"], use)
            self.now += 30 * MINUTE
        # Half a second is a later time, and two values for one time, or another end, give no rate.
        again = []
        for seconds, left, end, use in ((0, 30, ends, None), (1200, 20, ends, 30), (1200.5, 90, ends, None),
                                        (2400.5, 80, ends, 30), (2400.5, 70, ends, None), (3000, 60, ends + 7200, None)):
            row = self.limits(left, end, at=self.now - 3300 + seconds)
            again = readers.remember(again, row, self.config)
            self.assertEqual(readers.pace(again, row)["use"], use, seconds)
        # A reading that is too old, or a window without an end, gives no rate.
        self.now += 60 * MINUTE
        for row in (self.limits(30, ends, at=self.now - 90 * MINUTE), self.limits(29, None)):
            found = readers.pace(readers.remember(samples, row, self.config), row)
            self.assertEqual((found["use"], found["lasts"], bool(found["unknown"])), (None, None, True))

    def test_a_missing_old_or_broken_reading_is_unknown(self):
        self.config["accounts"] = ["claude1", "claude2", "claude3", "claude4"]
        day = self.now + 86400
        limit = {"kind": "weekly_all", "percent": 10, "resets_at": readers.iso(day)}
        self.quota("usage-1.json", {"at": self.now - 7200, "limits": [limit]})
        self.quota("usage-2.json", "{torn")
        self.quota("usage-3.json", {"at": self.now, "limits": [{**limit, "percent": None}]})
        self.quota("usage-6.json", {"at": self.now, "limits": [{**limit, "percent": True}]})
        self.quota("rate-limits-7.json", {"at": self.now, "limits": {"five_hour": {"used_percentage": True}}})
        self.quota("usage-5.json", {"at": self.now, "limits": [{**limit, "resets_at": "03:00"}]})
        rows = {row["account"]: row for row in readers.quotas(self.config)}
        for account in (*self.config["accounts"], "claude6", "claude7"):
            self.assertIsNone(rows[account]["left"]["value"], account)
            self.assertTrue(rows[account]["left"]["unknown"], account)
        self.assertEqual(rows["claude1"]["left"]["last"]["value"], 90)
        self.assertEqual((rows["claude5"]["left"]["value"], rows["claude5"]["resets_at"]), (90, None))
        # A placeholder, a number that is no percentage, and an earlier reading without its own time are no value.
        window = {"label": "7d", "remainingPercent": 50}
        for state, more, value in (("ok", {}, 50), ("ok", {"remainingPercent": 0, "unavailable": True}, None),
                                   ("ok", {"remainingPercent": 140}, None), ("unknown", {}, None)):
            account = {"provider": "codex", "state": state, "windows": [{**window, **more}]}
            name, key = readers.codex_file()
            self.quota(name, {"at": self.now, "profileKey": key, "snapshot": {"accounts": [account]}})
            self.assertEqual(self.rows()["codex", "7d"]["left"]["value"], value, (state, more))
        # The file of another profile, and one that does not say for which profile it is.
        account["windows"], account["state"] = [window], "ok"
        for name, more in (("codex-usage.json", {"profileKey": key}), (name, {"profileKey": "0" * 8}), (name, {})):
            for old in (self.base / "quota").glob("codex*"):
                old.unlink()
            self.quota(name, {"at": self.now, "snapshot": {"accounts": [account]}, **more})
            self.assertNotIn(("codex", "7d"), self.rows(), (name, more))

    def test_a_wait_ends_at_the_floor_at_a_reset_and_without_a_reading(self):
        def wait():
            with redirect_stdout(io.StringIO()):
                return fleet.wait_quota(self.config, "claude1", "5h", 5, 3600)

        ends = self.now + 20 * MINUTE
        self.limits(40, ends)
        self.after = {self.now + 10 * MINUTE: lambda: self.limits(4, ends)}
        self.assertEqual(wait(), fleet.REACHED)
        self.limits(40, ends)
        self.assertEqual(wait(), fleet.RESET)
        self.assertEqual(wait(), fleet.NO_READING)
        # Another end before the former one has passed is no reset.
        ends = self.now + 50 * MINUTE
        self.limits(40, ends)
        self.after = {self.now + 10 * MINUTE: lambda: self.limits(39, ends + 5 * 3600)}
        self.assertEqual(wait(), watch.NO_EVENT)
        # Neither 5.04 percent nor a rise in a window without an end is a floor or a reset.
        self.limits(5.04, None)
        self.after = {self.now + 10 * MINUTE: lambda: self.limits(6, None)}
        self.assertEqual(wait(), watch.NO_EVENT)


if __name__ == "__main__":
    unittest.main()

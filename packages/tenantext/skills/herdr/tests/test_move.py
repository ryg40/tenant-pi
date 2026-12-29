"""move.py: a refusal ends no process, a failed start prints the command that resumes the session, and the new command keeps
the session, account, model, level and role prompt. Nothing typed is lost, and no second agent gets the session.

The agent is a real shell process with the command line and the environment of a harness. Herdr 1 and herdr-core are
fakes, so no test reads or changes a real pane.
"""
import contextlib
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from caught_stderr import catch_stderr  # noqa: E402
from harness_edition import _common, shipped  # noqa: E402  (it sets the test paths before the first import of _common)
from test_core_layout import FakeCore, load, terminal  # noqa: E402

move = load("move.py")
SID = "11111111-2222-3333-4444-555555555555"
RULE = "─" * 40
FREE = {"claude": f"{RULE}\n❯ \n{RULE}\n  ⏸ plan mode on", "pi": f"{RULE}\n\n{RULE}\nfooter"}
RULED = {"claude": f"{RULE}\n❯ a draft\n  {RULE[2:]}\n❯ \n{RULE}\n  footer", "pi": f"{RULE}\na draft\n{RULE}\n\n{RULE}\nfooter"}
# A Pi pane of 18 columns: its scroll borders are too short to count as rules, and the draft holds two rules of its own.
NARROW = f"──── ↑ 1 more ────\nimportant\n{RULE[:12]}\n\n{RULE[:12]}\nwords\n──── ↓ 1 more ────\nfooter"
DRAFT = {"claude": f"{RULE}\n❯ a draft\n{RULE}\n  footer", "pi": f"{RULE}\na draft\n{RULE}\nfooter"}


def options(words):
    """{option: value} of a command of which each option has one value."""
    return dict(zip(words[::2], words[1::2], strict=True))


@unittest.skipIf(sys.platform == "darwin", "the fake agent needs /proc")
class Move(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-move-test-")
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.prompt = os.path.join(self.home, "state", "prompts", "proj-worker-1.md")
        os.makedirs(os.path.dirname(self.prompt))
        with open(os.path.join(self.home, "pi"), "w") as f:
            f.write("echo ready\nread wait\n")
        for name in ("claude2", "pi-launcher"):
            path = os.path.join(self.home, name)
            with open(path, "w") as f:
                f.write(f'#!/bin/sh\n# tenant-pi runtime: pi\nexec {self.home}/pi "$@"\n')
            os.chmod(path, 0o700)

    def agent(self, harness, extra=(), role="worker"):
        """Start the fake agent of `harness` and describe its pane. Its settings are no longer those of the start."""
        name = f"proj-{role}-1"
        self.prompt = os.path.join(self.home, "state", "prompts", name + ".md")
        open(self.prompt, "w").close()
        if harness == "claude":
            args = ["--model", "claude-old", "--effort", "low", "--permission-mode", "auto", "--allowedTools", "Read Bash(ls:*)",
                    "--append-system-prompt-file", self.prompt, "a first message"]
            folder = self.home.replace("/", "-").replace(".", "-").replace("_", "-")
            self.file = os.path.join(self.home, ".claude", "projects", folder, SID + ".jsonl")
            rows = [{"type": "permission-mode", "permissionMode": "auto"},
                    {"type": "assistant", "effort": "high", "message": {"role": "assistant", "model": "claude-m"}}]
            session, title = {"kind": "id", "value": SID}, ["claude", *args, *extra]
        else:
            self.file = os.path.join(self.home, "sessions", "session.jsonl")
            session, title = {"kind": "path", "value": self.file}, ["pi"]
            # The entries m2 and l2 are on a branch that the session left again.
            rows = [{"type": "session", "id": SID, "cwd": self.home},
                    {"type": "model_change", "id": "m1", "parentId": None, "provider": "prov", "modelId": "now"},
                    {"type": "thinking_level_change", "id": "l1", "parentId": "m1", "thinkingLevel": "high"},
                    {"type": "model_change", "id": "m2", "parentId": "l1", "provider": "prov", "modelId": "left"},
                    {"type": "thinking_level_change", "id": "l2", "parentId": "m2", "thinkingLevel": "low"},
                    {"type": "message", "id": "u1", "parentId": "l1", "message": {"role": "user", "content": "go on"}}]
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        with open(self.file, "w") as f:
            f.writelines(json.dumps(row) + "\n" for row in rows)
        program = os.path.join(self.home, "pi")
        env = {"PATH": f"{self.home}:/usr/bin:/bin", "CLAUDE_ACCOUNT_SLOT": "2", "OPENVIKING_RECALL_COMPRESS": "off", "PRIVATE": "not-shown"}
        # move.py reads the length of the command line of Pi, so the fake has that of the real start: `node <pi> <args>`.
        command = ["node", program, "--provider", "prov", "--model", "start", "--thinking", "low", "--append-system-prompt",
                   self.prompt, *extra]
        self.process = subprocess.Popen(command, executable="/bin/sh", cwd=self.home, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE)
        self.addCleanup(self.process.stdout.close)
        self.addCleanup(self.process.stdin.close)
        self.addCleanup(self.process.wait)
        self.addCleanup(self.process.kill)
        self.process.stdout.readline()
        self.title = title
        self.info = {"pane_id": "w9:p1", "tab_id": "w9:t1", "workspace_id": "w9", "agent": harness, "agent_status": "done",
                     "name": name, "cwd": self.home, "foreground_cwd": self.home, "agent_session": session}
        self.processes = [{"pid": self.process.pid, "name": harness, "argv": title}]
        self.shell = self.process.pid  # an ancestor of the agent, and not of this test
        self.screen, self.reads, self.on_read = FREE[harness], 0, lambda count: None
        self.record = {"harness": harness, "role": role, "name": name, "session": "subagent", "access": "write",
                       "web": False, "strict": False, "model": "prov/start", "thinking": "low",
                       "executable": os.path.join(self.home, "pi-launcher")}

    def run_move(self, core, *argv):
        """(exit code, stdout, stderr) of move.py for the fake agent. The end of the process is reaped as init does it."""
        def call(*args, timeout=None, not_started=127):
            return core(*args)

        def herdr(*args, timeout=None):
            if args[:2] == ("agent", "read"):
                self.reads += 1
                self.on_read(self.reads)
                return 0, None, self.screen
            return 0, {"result": {"workspaces": [{"workspace_id": "w9", "label": "proj"}], "tabs": []}}, ""

        launch = move.handoff.linux_launch
        patches = [
            *(mock.patch.object(module, "STATE_DIR", os.path.join(self.home, "state")) for module in (_common, move.spawn)),
            mock.patch.object(_common, "herdr", herdr), mock.patch.object(move, "herdr", herdr),
            mock.patch.object(move, "agent_info", lambda target: self.info and dict(self.info)),
            mock.patch.object(_common, "herdr1_processes",
                              lambda pane: ({"shell_pid": self.shell, "foreground_processes": self.processes}, "")),
            mock.patch.object(move, "require_backend", lambda script, core=False: {"backend": "herdr1"}),
            mock.patch.object(move, "require_handoff_ready", lambda found, script: None),
            mock.patch.object(move.handoff, "linux_launch",
                              lambda pid: ("", self.title) if pid == self.process.pid else launch(pid)),
            mock.patch.object(_common, "claude_core_session", lambda pid: SID),
            mock.patch.object(_common, "hc_command", lambda path=None: "hc"),
            *(mock.patch.object(module, "hc", call) for module in (_common, move, move.spawn)),
            mock.patch.dict(os.environ, {"HOME": self.home, "SHELL": "/bin/sh", "PATH": f"{self.home}:/usr/bin:/bin"}),
            mock.patch.object(sys, "argv", ["move.py", "w9:p1", *argv]),
        ]
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(out), catch_stderr(err):
            for patch in patches:
                stack.enter_context(patch)
            if self.record:
                _common.write_record("w9:p1", self.record)
            try:
                move.main()
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_a_refusal_ends_no_process_and_starts_no_terminal(self):
        def gone():
            if harness == "claude":  # its session file names no folder
                return self.info.update(agent_status="working")
            with open(self.file, encoding="utf-8") as f:
                text = f.read()
            with open(self.file, "w", encoding="utf-8") as f:
                f.write(text.replace(json.dumps(self.home), json.dumps(self.home + "/gone"), 1))

        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        cases = {
            "working": lambda: self.info.update(agent_status="working"),
            "blocked": lambda: self.info.update(agent_status="blocked"),
            "draft in the input": lambda: setattr(self, "screen", DRAFT[harness]),
            "no input box": lambda: setattr(self, "screen", "a picker"),
            "no session ID": lambda: self.info.pop("agent_session"),
            "no session file": lambda: os.remove(self.file),
            "two processes": lambda: self.processes.append(dict(self.processes[0], pid=other.pid)),
            "the pane of the script": lambda: setattr(self, "shell", os.getpid()),
            "the space has a coordinator": lambda: self.agent(harness, role="coordinator"),
            "a handoff is pending": lambda: self.record.update(handoff_attempt="0" * 32),
            "no role prompt": lambda: os.remove(self.prompt),
            "a draft with a rule": lambda: setattr(self, "screen", RULED[harness]),
            "a scrolled draft in a narrow pane": lambda: setattr(self, "screen", NARROW),
            "a missing folder": gone,
            "a draft of box characters": lambda: setattr(self, "screen", FREE[harness].replace(f"{RULE}\n", f"{RULE}\n│", 1)),
            "the record of an earlier agent": lambda: self.record.update(name="proj-worker-7"),
            "an empty session file": lambda: open(self.file, "w").close(),
            "unknown arguments": lambda: self.agent(harness, ["--no-tools" if harness == "pi" else "--no-such-option"]),
        }
        for harness in shipped("claude", "pi"):
            for case, change in cases.items():
                with self.subTest(harness=harness, case=case):
                    self.agent(harness)
                    change()
                    core = FakeCore(terminal("t1", role="coordinator"))
                    code, _, err = self.run_move(core, "--go")
                    self.assertEqual((code, core.did("run")), (move.EXIT["refused"], []), err)
                    self.assertIsNone(self.process.poll())

    def test_a_failed_start_gives_the_command_that_resumes_the_session(self):
        for harness in shipped("claude", "pi"):
            with self.subTest(harness=harness):
                self.agent(harness)
                core = FakeCore()

                def broken(*args, timeout=None):
                    return (1, {"error": {"kind": "name_taken"}}, "no terminal") if args[0] == "run" else core(*args)

                code, _, err = self.run_move(broken, "--go")
                self.assertEqual(code, move.EXIT["failed"], err)
                self.assertEqual(self.process.poll(), -signal.SIGTERM)
                words = shlex.split(err)
                session = ["claude2", "--resume", SID] if harness == "claude" else [self.record["executable"], "--session", self.file]
                start = words.index(session[0])
                self.assertEqual(words[start:start + 3], session)
                self.assertIn(self.prompt, words[start:])

    def test_a_change_after_the_plan_ends_no_process(self):
        def typed():
            self.screen = DRAFT[harness]

        def submitted():
            self.screen = "❯ a new task\n" + self.screen

        def handed_off():
            _common.write_record("w9:p1", dict(self.record, handoff_attempt="0" * 32))

        for harness in shipped("claude", "pi"):
            self.agent(harness)
            with mock.patch.object(move, "wait_session", lambda plan, address: ("moved", "idle")):
                self.assertEqual(self.run_move(FakeCore(), "--go")[0], 0)
            last = self.reads  # the read directly before the signal
            for change, read in ((typed, last), (submitted, last), (handed_off, last - 1)):
                with self.subTest(harness=harness, change=change.__name__):
                    self.agent(harness)
                    self.on_read = lambda count: change() if count == read else None
                    core = FakeCore()
                    code, _, err = self.run_move(core, "--go")
                    self.assertEqual((code, core.did("run")), (move.EXIT["refused"], []), err)
                    self.assertIsNone(self.process.poll())

    def test_a_process_that_cannot_be_read_has_not_ended(self):
        for handle in ("pidfd", "none"):
            with self.subTest(handle=handle):
                self.agent("pi")
                core, sent = FakeCore(), []

                def ignored(*args):  # the agent gets SIGTERM and goes on
                    sent.append(args)
                    self.unreadable = True

                self.unreadable, start, kill = False, _common.process_start, os.kill
                hidden = mock.patch.object(_common, "process_start",
                                           lambda pid, running=False: None if self.unreadable else start(pid, running))
                signals = (mock.patch.object(signal, "pidfd_send_signal", ignored) if handle == "pidfd" else
                           mock.patch.object(os, "kill", lambda pid, number: ignored(pid) if number else kill(pid, 0)))
                system = (contextlib.nullcontext() if handle == "pidfd" else
                          mock.patch.object(os, "pidfd_open", side_effect=OSError))
                with hidden, signals, system, mock.patch.object(move, "END_SECONDS", 0.5):
                    code, _, err = self.run_move(core, "--go")
                self.assertEqual((code, len(sent), core.did("run")), (move.EXIT["still_runs"], 1, []), err)

    def test_a_coordinator_that_appears_before_the_lock_stops_the_move(self):
        for harness in shipped("claude", "pi"):
            with self.subTest(harness=harness):
                self.agent(harness, role="coordinator")
                with mock.patch.object(move, "wait_session", lambda plan, address: ("moved", "idle")):
                    code, _, err = self.run_move(FakeCore(), "--go")
                self.assertEqual(code, 0, err)  # without the other coordinator this session moves
                self.agent(harness, role="coordinator")
                core, locked = FakeCore(), move.locked_file

                def late(*args):  # the space `proj` gets its first terminal while the move waits
                    core.terminals.setdefault("t1", terminal("t1", role="coordinator"))
                    return locked(*args)

                with mock.patch.object(move, "locked_file", late):
                    code, _, err = self.run_move(core, "--go")
                self.assertEqual((code, core.did("run")), (move.EXIT["refused"], []), err)
                self.assertIsNone(self.process.poll())

    def test_another_agent_in_the_pane_after_the_wait_for_the_lock_is_not_ended(self):
        for harness in shipped("claude", "pi"):
            with self.subTest(harness=harness):
                self.agent(harness)
                core, locked, seen = FakeCore(), move.locked_file, [self.process]

                def replaced(*args):
                    if len(seen) == 1:
                        self.agent(harness)
                        seen.append(self.process)
                    return locked(*args)

                with mock.patch.object(move, "locked_file", replaced):
                    code, _, err = self.run_move(core, "--go")
                self.assertEqual((code, core.did("run")), (move.EXIT["refused"], []), err)
                self.assertEqual([process.poll() for process in seen], [None, None])

    def test_a_lost_answer_never_starts_a_second_agent(self):
        def lost(listed, answer):
            def call(*args, timeout=None):
                if args[0] == "run":
                    core(*args)
                    core.terminals["t99"]["labels"].update(
                        args[i + 1].split("=", 1) for i, word in enumerate(args) if word == "--label")
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
                if args[0] == "ls" and core.did("run") and listed != "found":
                    return {"not yet": (0, {"terminals": []}, ""), "malformed": (0, {"terminals": [None]}, ""),
                            "no answer": (124, None, "timeout")}[listed]
                return core(*args)
            return call

        timeout, unavailable = (124, None, "timeout"), (5, {"error": {"kind": "unavailable"}}, "the core restarted")
        broken, unknown = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), move.EXIT["unknown"]
        for harness in shipped("claude", "pi"):
            for listed, answer, want in (("found", timeout, 0), ("not yet", timeout, unknown), ("no answer", timeout, unknown),
                                         ("not yet", unavailable, unknown), ("found", broken, 0), ("malformed", broken, unknown)):
                with self.subTest(harness=harness, listed=listed, answer=answer):
                    self.agent(harness)
                    core = FakeCore()
                    with mock.patch.object(move, "wait_session", lambda plan, address: ("moved", address)), \
                            mock.patch.object(move, "LOOK_SECONDS", 0):
                        code, _, err = self.run_move(lost(listed, answer), "--go")
                    self.assertEqual((code, len(core.did("run"))), (want, 1), err)

    @unittest.skipUnless(shipped("claude"), "this edition has no Claude Code")
    def test_a_mode_line_in_the_conversation_does_not_change_the_permission_mode(self):
        for transcript, want in (("auto", "auto"), ("bypassPermissions", "manual")):  # the start command names auto
            with self.subTest(transcript=transcript):
                self.agent("claude")
                with open(self.file, "a") as f:
                    f.write(json.dumps({"type": "permission-mode", "permissionMode": transcript}) + "\n")
                self.screen = "  ⏵⏵ bypass permissions on\n" + FREE["claude"].replace("⏸ plan mode on", "? for shortcuts")
                core = FakeCore()
                with mock.patch.object(move, "wait_session", lambda plan, address: ("moved", "idle")):
                    code, _, err = self.run_move(core, "--go")
                self.assertEqual(code, 0, err)
                run, = core.did("run")
                self.assertEqual(move.option(run, "--permission-mode"), want)
                self.assertNotIn("--dangerously-skip-permissions", run)

    def test_the_new_terminal_keeps_session_account_model_level_and_role_prompt(self):
        want = {"claude": ["claude2", "--resume", SID, "--model", "claude-m", "--effort", "high", "--permission-mode", "plan",
                           "--allowedTools", "Read Bash(ls:*)", "--append-system-prompt-file", self.prompt],
                "pi": [os.path.join(self.home, "pi-launcher"), "--session", os.path.join(self.home, "sessions", "session.jsonl"),
                       "--provider", "prov", "--model", "now", "--thinking", "high", "--append-system-prompt", self.prompt]}
        for harness in shipped("claude", "pi"):
            with self.subTest(harness=harness):
                self.agent(harness)
                core = FakeCore(terminal("t1", role="coordinator"))
                with mock.patch.object(move, "wait_session", lambda plan, address: ("moved", "idle")):
                    code, _, err = self.run_move(core, "--go")
                self.assertEqual(code, 0, err)
                run, = core.did("run")
                program = run[run.index("env") + 1:]
                self.assertEqual(program[:4], ("OPENVIKING_RECALL_COMPRESS=off", *want[harness][:3]))
                self.assertEqual(options(program[4:]), options(want[harness][3:]))
                self.assertIn("herdr.space=sp1", run)  # the space that exists, not a second one of that name
                with open(os.path.join(self.home, "state", "panes", "t99.json")) as f:
                    record = json.load(f)
                self.assertEqual((record["role"], record["name"], record["workspace"], record["workspace_id"]),
                                 ("worker", "proj-worker-1", "proj", "sp1"))


if __name__ == "__main__":
    unittest.main()

"""Coordinator transfer, rollback and retirement on herdr-core.

The fake `hc` of test_core_layout.py keeps the terminals. A fake `subprocess` stands for spawn.py and ask.py.
No herdr-core is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import datetime
import errno
import fcntl
import hashlib
import io
import json
import os
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_core_layout import CoreCase, FakeCore as LayoutCore, init, load, terminal as layout_terminal  # noqa: E402

import _common  # noqa: E402
from harness_edition import full_edition, shipped  # noqa: E402

# The coordinator harness of the edition (claude in the full edition, pi in the core edition) and its herdr-core app.
COORDINATOR_HARNESS = shipped("claude", "pi")[0]
COORDINATOR_APP = {"claude": "claude-code", "pi": "pi"}[COORDINATOR_HARNESS]


def terminal(*args, **kwargs):
    """A terminal of the fake herdr-core whose agent is the coordinator harness of the edition."""
    found = layout_terminal(*args, **kwargs)
    found["status"]["app"] = COORDINATOR_APP
    return found

def herdr1_cli(pids, session="s-one"):
    """Stands for `_common._run_json` with the output of Herdr 0.9.5. `pids`: the harness process of each pane.
    The processes are not real ones: patch `_common.process_start` too.

    `herdr agent get` gives no process number. Only `herdr pane process-info` has it, with the MCP servers of the
    harness in the same process group. A program of the system runs for real: on macOS `_common` reads the boot with
    sysctl and can read a parent process with ps, where Linux has /proc."""
    system = _common._run_json

    def run(argv, timeout=None):
        if os.path.basename(argv[0]) in ("sysctl", "ps"):
            return system(argv, timeout)
        if argv[1:3] == ["agent", "get"]:
            return 0, dict(id="cli:agent:get", result=dict(type="agent_info", agent=dict(
                agent="claude", agent_session=dict(agent="claude", kind="id", source="herdr:claude", value=session),
                agent_status="idle", cwd="/work/proj", focused=False, foreground_cwd="/work/proj", interactive_ready=True,
                name="new", pane_id=argv[3], revision=3, state_change_seq=34, tab_id="w:t1", terminal_id="term_1",
                terminal_title="title", terminal_title_stripped="title", workspace_id="w"))), ""
        assert argv[1:4] == ["pane", "process-info", "--pane"], argv
        pid = pids[argv[4]]
        return 0, dict(id="cli:pane:process_info", result=dict(type="pane_process_info", process_info=dict(
            pane_id=argv[4], shell_pid=100, foreground_process_group_id=pid, foreground_processes=[
                dict(argv=["/usr/bin/uv", "tool"], cmdline="/usr/bin/uv tool", cwd="/work/proj", name="uv", pid=pid + 1),
                dict(argv=["/bin/claude"], cmdline="/bin/claude", cwd="/work/proj", name="claude", pid=pid)]))), ""
    return run


handoff = load("handoff.py")
EXIT = {name: entry["code"] for name, entry in _common.CONTRACT["handoff"]["exit"].items()}
MARKER = _common.CONTRACT["handoff"]["accepted_marker"]
LINUX_PROC = os.path.isdir("/proc") and hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal")


class FakeScripts:
    """Stands for the `subprocess` module of handoff.py: spawn.py starts t9, ask.py answers from a list."""

    TimeoutExpired = subprocess.TimeoutExpired
    SubprocessError = subprocess.SubprocessError
    DEVNULL = subprocess.DEVNULL
    PIPE = subprocess.PIPE

    def __init__(self, replies, core):
        self.replies = list(replies)  # (exit code, reply text) for each ask.py call
        self.core = core
        self.calls = []
        self.spawns = []  # the command of each spawn.py call
        self.helpers = []  # each helper that handoff.py started
        self.sent = []  # (target, prompt) of each ask.py call

    def Popen(self, cmd, **kwargs):
        if cmd[0] == "/bin/ps":
            return self.core.ps
        # The intermediate process that starts the helper and exits.
        self.helpers.append(types.SimpleNamespace(address=cmd[-1], space=cmd[-2],
                                                  after_kill=bool(self.core.did("kill"))))
        self.calls.append("helper")
        return types.SimpleNamespace(wait=lambda timeout=None: 0)

    def run(self, cmd, **kwargs):
        if cmd[0] == "/usr/sbin/lsof":
            return subprocess.CompletedProcess(cmd, 0, self.core.channels, b"")
        script = os.path.basename(cmd[1])
        self.calls.append(script)
        if script == "spawn.py":
            self.spawns.append(cmd)
            self.core.terminals["t9"] = dict(terminal("t9", role="coordinator", name="proj-coordinator-2"), parent="t1", pid=4242)
            key = cmd[cmd.index("--handoff-attempt") + 1]
            self.core.terminals["t9"]["labels"]["skill.handoff"] = key
            coordinator_record("t9", name="proj-coordinator-2", owner_pane_id="t1", self=False,
                               handoff_attempt=key,
                               harness=cmd[cmd.index("--harness") + 1], handoff_file=cmd[cmd.index("--handoff-file") + 1])
            out = json.dumps({"pane_id": "t9", "name": "proj-coordinator-2"})
            return types.SimpleNamespace(returncode=0, stdout=out + "\n", stderr="")
        self.sent.append((cmd[2], cmd[cmd.index("--text") + 1]))
        code, reply = self.replies.pop(0)
        _, _, pin = json.loads(cmd[cmd.index("--handoff") + 1])
        request = self.sent[-1][1].split()[1].rstrip(".")
        if callable(reply):
            return subprocess.CompletedProcess(cmd, code, reply(request, pin), "")
        if pin is None and reply.startswith(MARKER):
            reason, pin = "accepted", ["/transcript", 1, "a" * 64]
        elif pin and code in (0, 4, 124):
            reason = "question" if code == 4 else "received"
        else:
            reason, pin, code = "no turn", None, 5
        out = json.dumps(["t9", request, reason, pin, "/transcript"])
        return types.SimpleNamespace(returncode=code, stdout=out, stderr="")


def coordinator_record(address, space="sp1", **extra):
    _common.write_record(address, dict({"pane_id": address, "role": "coordinator", "harness": COORDINATOR_HARNESS,
                                        "workspace_id": space, "session": "primary", "self": True,
                                        "backend": "herdr-core", "created_at_epoch": time.time()}, **extra))


class FakeCore(LayoutCore):
    def __call__(self, *args, timeout=None):
        result = super().__call__(*args, timeout=timeout)
        if args[0] == "kill":
            self.terminals[args[1]]["state"] = "finished"
        return result


class FailingCore(FakeCore):
    """A FakeCore whose answer to one command is the given (exit code, JSON, raw text)."""

    def __init__(self, *terminals, fail=None, answer=None):
        super().__init__(*terminals)
        self.fail, self.answer = fail, answer

    def __call__(self, *args, timeout=None):
        if args[0] == self.fail:
            self.calls.append(args)
            return self.answer
        return super().__call__(*args, timeout=timeout)


class CoreHandoff(CoreCase):
    def setUp(self):
        super().setUp()
        self.real_scan = handoff.long_commands
        for patch in (mock.patch.object(handoff.sys, "platform", "linux"),
                      mock.patch.object(handoff, "agent_process", return_value=None),
                      mock.patch.object(handoff, "long_commands", return_value=[])):
            patch.start()
            self.addCleanup(patch.stop)
        self.file = os.path.join(self.home, "handoff.md")
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("# Handoff\n\nState of the work.\n")

    def handoff(self, core, replies=((0, f"{MARKER} first step"), (124, "")), extra=()):
        core.terminals["t1"].setdefault("pid", 1234)
        scripts = FakeScripts(replies, core)
        with mock.patch.multiple(handoff, subprocess=scripts, launch=scripts.run):
            code, out = self.run_main(handoff, core, core.terminals["t1"],
                                      ["handoff.py", "--file", self.file, "--timeout", "5", *extra])
        self.helpers, self.spawns, self.sent, self.last_out = scripts.helpers, scripts.spawns, scripts.sent, out
        return code, scripts.calls

    def removed(self, core, address, space="sp1", created_ms=None, pid=None):
        """The `hc rm` calls of the helper for `address` after the kill, in the fake core."""
        t = core.terminals.get(address) or {}
        if created_ms is None:
            created_ms = t.get("created_ms")
        if pid is None:
            pid = t.get("pid")
        with mock.patch.object(handoff, "hc", core), mock.patch.object(_common, "hc", core):
            handoff.remove_when_finished(address, space, seconds=0, pause=0, created_ms=created_ms, pid=pid)
        return [c[:2] for c in core.did("rm")]

    def test_missing_cleanup_warns_before_the_observer_deadline(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"))
        before = time.time()
        self.assertEqual(self.handoff(core)[0], EXIT["done"])
        with open(os.path.join(self.home, "handoffs.jsonl")) as f:
            key = json.loads(f.readline())["attempt"]
        data = handoff.attempts.read_attempt(self.file, key)
        # The fake driver acknowledges closure without running the detached observer.
        now = time.time() + handoff.CLEANUP_CHECK
        self.assertLess(now, data["cleanup_deadline"])
        self.assertFalse(list(handoff.attempts.cleanup_alerts("sp1", before + handoff.CLEANUP_CHECK - 1)))
        self.assertTrue(any(key in a for a in handoff.attempts.cleanup_alerts("sp1", now)))
        handoff.record_cleanup(data, "removed")
        self.assertFalse(list(handoff.attempts.cleanup_alerts("sp1", now)))

    def test_mac_wait_filters_need_reciprocal_pipes_and_an_open_wait(self):
        key = "a" * 16
        task = dict(key=key, space="sp1", pane="t2", role="worker", created_ms=1, deadline=time.time() + 60,
                    attempt=1, state="sent", send="none", files=_common.task_files("sp1", key),
                    owner={"address": "t1", "created_ms": 1})
        _common.ledger_update("sp1", lambda data: data["tasks"].update({key: task}))
        shell = os.path.realpath("/bin/bash")
        launch = {2: (shell, ("bash", "-c", "eval ...")), 3: (shell, ("bash", "launch.sh")),
                  4: ("python", ("python", os.path.join(handoff.HERE, "watch.py"), "--task", key, "--space", "sp1")),
                  5: (os.path.realpath("/usr/bin/tail"), ("tail", "-3")),
                  6: (os.path.realpath("/usr/bin/cut"), ("cut", "-c1-300")),
                  7: (os.path.realpath("/usr/bin/cut"), ("cut", "-c1-300", "file"))}
        parents = {2: 1, 3: 2, 4: 3, 5: 3, 6: 3, 7: 3}
        streams = (b"p4\0\nf1\0tPIPE\0d0x1\0n->0x2\0\np5\0\nf0\0tPIPE\0d0x2\0n->0x1\0\n"
                   b"f1\0tPIPE\0d0x3\0n->0x4\0\np6\0\nf0\0tPIPE\0d0x4\0n->0x3\0\n"
                   b"p7\0\nf0\0tPIPE\0d0x2\0n->0x1\0\n")
        def classify(out):
            result = types.SimpleNamespace(returncode=0, stderr=b"", stdout=out)
            with mock.patch.object(subprocess, "run", return_value=result):
                return handoff.task_waits(list(launch), parents, launch.get, "python", mac=True,
                                          authority=("sp1", {"address": "t1", "created_ms": 1}))
        # macOS shows no wait channel: the shells 2 (`eval ...`) and 3 (a shell script) show no positive evidence
        # that they only wait, so they stay jobs, and with them each filter: no wrapper proves the pipeline.
        self.assertEqual(classify(streams), {4})
        patch = mock.patch.object(handoff, "mac_wait_launcher", lambda pid, *a: pid == 3)  # a shell with that proof
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(classify(streams), {3, 4, 5, 6})
        self.assertEqual(classify(streams.replace(b"n->0x1", b"n->0x9")), {3, 4})
        _common.ledger_update("sp1", lambda data: data["tasks"][key].update(send="sending"))
        self.assertFalse(classify(streams))
        launch[5] = ("/work/bin/tail", ("tail", "-3"))  # another program with that name
        _common.ledger_update("sp1", lambda data: data["tasks"][key].update(send="none"))
        self.assertEqual(classify(streams), {3, 4})
        one, real = "/usr/bin/coreutils", os.path.realpath  # one binary for all names: the called name counts
        with mock.patch.object(os.path, "realpath", lambda p: one if p in ("/usr/bin/tail", "/usr/bin/cut") else real(p)):
            launch[5], launch[6] = (one, ("tail", "-3")), (one, ("cut", "-c1-300"))
            self.assertEqual(classify(streams), {3, 4, 5, 6})
            launch[6] = (one, ("tee", "-c1-300"))
            self.assertEqual(classify(streams), {3, 4, 5})

    def test_a_caller_without_a_valid_coordinator_record_starts_nothing(self):
        for case, write in (("no record", lambda: None),
                            ("a stale record", lambda: coordinator_record("t1", created_at_epoch=time.time() - 3600)),
                            ("a worker record", lambda: coordinator_record("t1", role="worker", self=False)),
                            ("a coordinator record of another space", lambda: coordinator_record("t1", space="sp2"))):
            with self.subTest(case=case):
                _common.remove_record("t1")
                write()
                core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
                code, scripts = self.handoff(core)
                self.assertEqual(code, EXIT["usage"])
                self.assertEqual(scripts, [])
                self.assertEqual((core.did("run"), core.did("kill")), ([], []))

    def test_check_caller_refuses_a_worker_pane_and_starts_or_writes_nothing(self):
        panes_dir = os.path.join(_common.STATE_DIR, "panes")
        worker_tab = _common.core_role_tab({"herdr.space": "sp1", "herdr.tab": "tb1"}, "worker")
        for case, role, tab, name, write, want_code, want_role in (
                ("worker label only", "worker", "tb1", None, lambda: None, EXIT["task_role"], "role=worker"),
                ("worker record", None, "tb1", None, lambda: coordinator_record("t1", role="worker", self=False),
                 EXIT["task_role"], "role=worker"),
                ("worker tab only", None, worker_tab, "bash", lambda: None, EXIT["task_role"], "role=worker"),
                ("registered coordinator", "coordinator", "tb1", None, lambda: coordinator_record("t1"),
                 EXIT["done"], "role=coordinator"),
                ("first-tab unregistered", None, "tb1", None, lambda: None, EXIT["usage"], "role=none")):
            with self.subTest(case=case):
                _common.remove_record("t1")
                write()
                before = sorted(os.listdir(panes_dir)) if os.path.isdir(panes_dir) else []
                core = FakeCore(terminal("t1", role=role, tab=tab, name=name))
                scripts = FakeScripts((), core)
                with mock.patch.object(handoff, "subprocess", scripts):
                    code, out = self.run_main(handoff, core, core.terminals["t1"], ["handoff.py", "--check-caller"])
                after = sorted(os.listdir(panes_dir)) if os.path.isdir(panes_dir) else []
                self.assertEqual(code, want_code, out)
                self.assertIn(want_role, out)
                self.assertEqual((scripts.calls, core.calls, after), ([], [], before))

    def receipt_case(self, harness, case, sends=None):
        """Run both real scripts. The fake core loses the work send reply without advancing its turn. `sends`: the
        expected count of work sends (default: one, and none after a refused acceptance)."""
        from test_core_ask import AskCase, ask
        import role_set

        coordinator_record("t1")
        core = FakeCore(dict(terminal("t1", role="coordinator"), pid=1234))
        scripts = FakeScripts((), core)
        path, parent = None, None
        work_sends, before_work, late, late_reads, waits = [], [], [], [], []
        if harness == "pi" and case == "exact":  # As on a kit host: the default sessions folder links into a profile.
            for folder in ("profiles/kit/sessions", "agent"):
                os.makedirs(os.path.join(self.home, ".pi", folder))
            os.symlink("../profiles/kit/sessions", os.path.join(self.home, ".pi", "agent", "sessions"))

        def append(role, content, **extra):
            nonlocal parent
            key = uuid.uuid4().hex[:8]
            stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
            plain = extra.pop("plain", False)  # Claude Code writes a local command as a string.
            msg = dict(role=role, content=content if plain or isinstance(content, list)
                       else [dict(type="text", text=content)])
            if harness == "pi":
                if role == "assistant":
                    msg["stopReason"] = "stop"
                row = dict(type="message", id=key, parentId=parent, timestamp=stamp, message=msg)
            elif harness == "claude":
                row = dict(type=role, uuid=key, parentUuid=parent, message=msg, **extra)
            else:
                kind = "USER_INPUT" if role == "user" else "PLANNER_RESPONSE"
                if role == "user":
                    content = f"<USER_REQUEST>{content}</USER_REQUEST>"
                row = dict(type=kind, status="DONE", content=content, created_at=stamp)
            with open(path, "a") as f:
                f.write(json.dumps(row) + "\n")
            parent = key

        def local_command():
            append("user", "<local-command-caveat>Not a request.</local-command-caveat>", isMeta=True, plain=True)
            for text in () if case == "local output" else ("<command-name>/effort</command-name>\n <command-message>effort</command-message>\n"
                         " <command-args></command-args>", "<local-command-stdout>Set effort</local-command-stdout>"):
                append("user", text, plain=True)
            if case == "local output":
                append("user", "<local-command-stdout>Set effort</local-command-stdout>", plain=True)

        def late_row(_):
            waits.append(1)
            if case == "local panel turn" and len(waits) == 1:
                core.terminals["t9"]["turn"] += 1
            if case == "local late" and len(work_sends) == 1 and not late:
                late.append(append("user", f'<hc from="t1 source">{work_sends[0]}</hc>'))

        def local_send(prompt):
            """A send while the person runs a local command: what the core answers and what the transcript shows."""
            target = core.terminals["t9"]
            first = len(work_sends) == 1
            if case in ("local before", "local panel closes", "local panel turn") or (case == "local lost" and not first):
                append("user", f'<hc from="t1 source">{prompt}</hc>')
                target["status"]["state"] = "working"
                return 0, dict(started=True, turn=1), ""
            if first:
                local_command()
            if case == "local typed":
                append("user", "finish handoff", origin={"kind": "human"})
            elif case == "local queued":
                with open(path, "a") as f:
                    f.write(json.dumps(dict(type="queue-operation", operation="enqueue", content="x")) + "\n")
            elif case == "local turn":
                target["turn"] += 1
            elif case == "local timeout":
                return 124, None, ""
            elif case == "local no answer":
                return 5, dict(error=dict(data=dict(kind="unavailable"))), ""
            answer = {} if case == "local no field" else dict(started=case == "local started")
            return 0, dict(answer, turn=1, hold_reason="draft"), ""

        def screen():
            if case == "local no box":
                return "Select an effort level"
            pasted = case == "local pasted" or (case == "local pasted later" and late_reads)
            rule = "\u2500" * 40
            if (case == "local panel first" or (case == "local panel" and work_sends)
                    or (parent and not work_sends and (case == "local panel stays"
                                                       or case in ("local panel closes", "local panel turn") and not waits))):
                # A panel of Claude Code takes the keys above an empty box.
                return f"history\n{rule}\n  1. Yes\n\n  enter to confirm \u00b7 esc to cancel\n{rule}\n\u276f \n{rule}\n  status line"
            return f"history\n{rule}\n\u276f {'[Pasted text #2 +9 lines]' if pasted else ''}\n{rule}\n  status line"

        def transport(*args, **kwargs):
            if args[0] == "read" and case.startswith("local"):
                reply = 0, dict(text=screen(), complete=True), ""
                late_reads.extend(work_sends[:1])  # The next read is not the first one after the work send.
                core.calls.append(args)
                return reply
            if args[0] != "send":
                return core(*args, **kwargs)
            prompt = args[-1]
            target = core.terminals["t9"]
            if not parent:
                append("user", f'<hc from="t1 source">{prompt}</hc>')
                if case in ("skill", "picture", "second input"):  # Rows of the acceptance turn before its reply.
                    call = "toolu_" + case[:5]
                    append("assistant", [dict(type="tool_use", id=call, name="Skill" if case == "skill" else "Read",
                                              input={})])
                    append("user", [dict(type="tool_result", tool_use_id=call, content="done")], toolUseResult={})
                    if case == "skill":
                        append("user", "The text of the skill.", isMeta=True, sourceToolUseID=call)
                    elif case == "picture":  # Claude Code links this row to no tool call.
                        append("user", "[Image: original 800x600]", isMeta=True)
                    else:
                        append("user", "Please also check the build.")
                reply = MARKER + " read the plan"
                if case == "exact":  # Only the first line of the reply counts.
                    reply += ". I have not started any work.\n\nThe first step is the ledger."
                elif case == "later line":
                    reply = "I read the plan.\n" + reply
                elif case == "period":  # The form of a live Claude Code reply.
                    reply = MARKER + ". First step: read the plan."
                elif case == "glued":
                    reply = MARKER + "X read the plan"
                elif case == "bare":  # No step on the line of the marker.
                    reply = MARKER + ".\nFirst step: read the plan."
                append("assistant", reply)
                target["status"]["state"] = "done"
                if case == "local before":
                    before_work.append(local_command)
                return 0, dict(started=True, wait=dict(reason="status", status="done", ended=True)), ""
            work_sends.append(prompt)
            if case.startswith("local"):
                return local_send(prompt)
            if case == "held":
                return 124, None, ""
            target["status"]["state"] = "working"
            if case in ("competing", "unrelated"):
                append("user", "another request")
                if case == "competing":
                    append("assistant", "other reply")
            if case != "unrelated":
                content = f'<hc from="t1 source">{prompt}</hc>'
                if case == "paste":
                    content = f'\n\n<pasted_content id="390e">\n{content}\n</pasted_content id="390e">\n'
                append("user", content)
            return 124, None, "uncertain"

        fstat = os.fstat
        growing = case == "growing"

        def during_read(fd):
            nonlocal growing
            st = fstat(fd)
            if growing and work_sends and os.path.samestat(st, os.stat(path)):
                append("assistant", "work in progress")
                growing = False
            return st

        def run(cmd, **kwargs):
            nonlocal path
            if os.path.basename(cmd[1]) == "spawn.py":
                result = spawn(cmd, **kwargs)
                target = core.terminals["t9"]
                target.update(pid=4242, turn=1)
                target["status"]["app"] = {"pi": "pi", "claude": "claude-code", "agy": "antigravity"}[harness]
                coordinator_record("t9", name=target["name"], owner_pane_id="t1", self=False,
                                   handoff_attempt=cmd[cmd.index("--handoff-attempt") + 1],
                                   harness=harness, cwd=target["cwd"], handoff_file=self.file)
                if harness == "pi":
                    sid = cmd[cmd.index("--session-id") + 1] if "--session-id" in cmd else uuid.uuid4().hex
                    folder = os.path.join(self.home, ".pi", "agent", "sessions", _common.pi_session_dir_name(target["cwd"]))
                    os.makedirs(folder, exist_ok=True)
                    path = os.path.join(folder, f"time_{sid}.jsonl")
                    with open(path, "w") as f:
                        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
                        f.write(json.dumps(dict(type="session", id=sid, cwd=target["cwd"], timestamp=stamp)) + "\n")
                elif harness == "claude":
                    path = AskCase.claude_session(self, uuid.uuid4().hex, pid=4242)
                else:
                    path = os.path.join(_common.agy_brain_dir(), uuid.uuid4().hex, _common.AGY_TRANSCRIPT)
                    os.makedirs(os.path.dirname(path))
                    open(path, "w").close()
                return result
            if before_work and json.loads(cmd[cmd.index("--handoff") + 1])[2]:
                before_work.pop()()
            code, out = self.run_main(ask, transport, core.terminals["t1"], cmd[1:])
            return subprocess.CompletedProcess(cmd, code, out, "")

        spawn = scripts.run
        scripts.run = run
        with mock.patch.multiple(handoff, subprocess=scripts, launch=run, SEND_SECONDS=5 if growing or case in ("local panel closes", "local panel turn") else 0), \
                mock.patch.object(role_set, "agy_transcript", lambda *_: path), \
                mock.patch.object(ask.time, "sleep", side_effect=late_row), \
                mock.patch.object(ask, "UNSENT_SECONDS", 0.2 if case == "local late" else 0), \
                mock.patch.object(os, "fstat", during_read), \
                mock.patch.dict(os.environ, PI_CODING_AGENT_DIR=self.home, CLAUDE_CONFIG_DIR="", XDG_STATE_HOME=""):
            code, out = self.run_main(handoff, core, core.terminals["t1"],
                                      ["handoff.py", "--file", self.file, "--harness", harness, "--timeout", "5"])
        # No replay, including a replay with a different request ID. A refused acceptance sends no work.
        if sends is None:
            sends = 0 if case in ("second input", "later line", "glued", "bare") else 1
        self.assertEqual(len(work_sends), sends, out)
        self.assertLessEqual(len(set(work_sends)), 1)
        self.assertFalse(growing, "The growth hook did not append a transcript row during the read.")
        return code, [call[1] for call in core.did("kill")]

    def test_held_send_records_the_reason_without_replay(self):
        self.assertEqual(self.receipt_case(COORDINATOR_HARNESS, "held"), (EXIT["delivery_unconfirmed"], []))
        with open(os.path.join(self.home, "handoffs.jsonl")) as journal:
            outcome = next(row for row in map(json.loads, journal) if row["status"] == "unknown")
        self.assertIn(_common.CONTRACT["ask"]["exit"]["no_turn"]["handoff_hold"], outcome["cause"])

    @full_edition
    def test_a_local_command_that_takes_the_work_prompt_permits_one_more_send(self):
        self.assertEqual(self.receipt_case("claude", "local before"), (EXIT["done"], ["t1"]))
        self.assertEqual(self.receipt_case("claude", "local lost", sends=2), (EXIT["done"], ["t1"]))
        # The second send is the last one, also when a local command takes it too.
        self.assertEqual(self.receipt_case("claude", "local always", sends=2), (EXIT["delivery_unconfirmed"], []))

    @full_edition
    def test_an_uncertain_work_send_beside_a_local_command_is_never_repeated(self):
        for case in ("output", "no field", "typed", "queued", "turn", "started", "timeout", "no answer", "no box", "panel", "pasted", "pasted later"):
            with self.subTest(case=case):
                self.assertEqual(self.receipt_case("claude", "local " + case, sends=1),
                                 (EXIT["delivery_unconfirmed"], []))
        self.assertEqual(self.receipt_case("claude", "local panel first", sends=0), (EXIT["not_accepted"], ["t9"]))
        # The row of the first send comes after the answer of the core: it is a receipt, not a lost send.
        self.assertEqual(self.receipt_case("claude", "local late", sends=1), (EXIT["done"], ["t1"]))

    @full_edition
    def test_the_work_prompt_waits_for_the_end_of_an_open_panel(self):
        self.assertEqual(self.receipt_case("claude", "local panel closes"), (EXIT["done"], ["t1"]))
        self.assertEqual(self.receipt_case("claude", "local panel stays", sends=0), (EXIT["delivery_unconfirmed"], []))
        # A turn ended during the wait, and the transcript does not show it yet.
        self.assertEqual(self.receipt_case("claude", "local panel turn", sends=0), (EXIT["delivery_unconfirmed"], []))

    def test_no_second_work_send_without_its_saved_decision(self):
        save = handoff.attempts.save

        def refuse(data, phase, **facts):
            if facts.get("resend"):
                raise handoff.attempts.AttemptError("disk full")
            return save(data, phase, **facts)
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"))
        lost = lambda request, pin: json.dumps(["t9", request, handoff.NOT_DELIVERED, None, pin[0]])
        with mock.patch.object(handoff.attempts, "save", refuse):
            code, _ = self.handoff(core, replies=((0, MARKER + " x"), (5, lost), (0, "")))
        self.assertEqual((code, len(self.sent), core.did("kill")), (EXIT["delivery_unconfirmed"], 2, []))

    @unittest.skipUnless(LINUX_PROC, "needs Linux process support")
    def test_adoption_needs_a_live_wait_of_the_successor_for_each_open_wait(self):
        old = dict(terminal("t1", role="coordinator"), parent="t0")
        core = FakeCore(old)
        key = uuid.uuid4().hex[:16]  # The test reads real processes: another run must not follow this task.
        # The old coordinator got this wait in an earlier handoff, from t0.
        task = dict(key=key, pane="t2", space="sp1", role="worker", created_ms=1, deadline=time.time() + 600,
                    owner=dict(address="t0", created_ms=7), state="sent", attempt=1, send="sent", sent_turn=1,
                    files=_common.task_files("sp1", key))
        _common.ledger_update("sp1", lambda data: data["tasks"].update({key: task}))
        with open(os.path.join(self.home, "handoffs.jsonl"), "w") as journal:
            journal.write(json.dumps(dict(status="recorded", old_pane_id="t0", new_pane_id="t1")) + "\n")
        attempt = self.uncertain_handoff(core, owner_pane_id="t0", handoff_file=self.file)
        argv = ("--task", key, "--space", "sp1", "--wait-only")

        def scan(agent, authority=None):
            """The old pane runs only the wait of this task."""
            return [] if handoff.open_task_wait(argv, authority=authority) else [dict(pid=os.getpid(), start=1)]

        skill = os.path.join(self.home, "skill")
        os.mkdir(skill)
        for folder in (self.home, skill):
            with open(os.path.join(folder, "watch.py"), "w") as f:
                f.write("import time\nprint('ready', flush=True)\ntime.sleep(60)\n")

        def follow(address, folder=skill):
            flags = ["-B"] if folder == skill else []  # a Python flag before the script changes nothing
            wait = subprocess.Popen([sys.executable, *flags, f"{folder}/watch.py", *argv, "--handoff"],
                                    stdout=subprocess.PIPE,
                                    env=dict(os.environ, HC_TERMINAL_ID=address))
            self.addCleanup(lambda: (wait.kill(), wait.wait(), wait.stdout.close()))
            wait.stdout.readline()

        def offered():
            with mock.patch.object(handoff.attempts, "observe", lambda data, pane: core.terminals[pane]):
                _, out = self.run_main(handoff, core, core.terminals["t9"],
                                       ["handoff.py", "--reconcile", "--attempt", attempt])
            return "--adopt" in json.loads(out)["next"].split()

        with mock.patch.multiple(handoff, HERE=skill, long_commands=scan, alive=lambda *_: True):
            # No follower, then the wait of another terminal, then another program with the name watch.py.
            for follower in ((), ("t1",), ("t9", self.home)):
                if follower:
                    follow(*follower)
                self.assertFalse(offered())
                self.assertEqual(self.adopt(core, attempt), EXIT["close_failed"])
                self.assertFalse(core.did("kill"))
            follow("t9")
            self.assertTrue(offered())
            self.assertEqual(self.adopt(core, attempt), EXIT["done"])
        self.assertEqual({call[1] for call in core.did("kill")}, {"t1"})

    def uncertain_handoff(self, core, **record):
        coordinator_record("t1", **record)
        with mock.patch.object(handoff, "SEND_WAIT", 0):
            code, _ = self.handoff(core, replies=((0, MARKER), (5, "")))
        self.assertEqual(code, EXIT["delivery_unconfirmed"])
        with open(os.path.join(self.home, "handoffs.jsonl")) as journal:
            return next(row["attempt"] for row in map(json.loads, journal) if row["status"] == "unknown")

    def adopt(self, core, key, caller="t9"):
        with mock.patch.object(handoff, "start_removal", return_value=True):
            return self.run_main(handoff, core, core.terminals[caller], ["handoff.py", "--adopt", "--attempt", key])[0]

    def test_only_the_candidate_can_adopt_and_close_the_retired_pane(self):
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t3", role="coordinator"))
        coordinator_record("t3", handoff_file=self.file)
        key = self.uncertain_handoff(core)
        self.assertEqual(self.adopt(core, key, "t3"), EXIT["usage"])
        self.assertFalse(core.did("kill"))
        with mock.patch.object(handoff, "send_second") as send:
            self.assertEqual(self.adopt(core, key), EXIT["done"])
        send.assert_not_called()
        self.assertEqual({call[1] for call in core.did("kill")}, {"t1"})
        data = handoff.attempts.read_attempt(self.file, key)
        self.assertEqual(handoff.attempts.journal(data), ("recorded", "adopted", "committed"))

    def test_adoption_preserves_an_unanswered_question(self):
        core = FakeCore(terminal("t1", role="coordinator"))
        key = self.uncertain_handoff(core)
        with open(self.file, "a") as note:
            note.write(f"\n{handoff.QUESTION_SECTION}\n\nContinue?\n")
        self.assertEqual(self.adopt(core, key), EXIT["close_failed"])
        self.assertFalse(core.did("kill"))

    def check_late_change(self, change):
        core = FakeCore(terminal("t1", role="coordinator"))
        key = self.uncertain_handoff(core)
        data = handoff.attempts.read_attempt(self.file, key)
        get = handoff.core_get
        scanning = changed = False
        jobs = []

        def scan(agent, **_):
            nonlocal scanning, changed
            if not changed and handoff.attempts.journal(data)[1] == "adopted":
                scanning = True
                if change == "marker":
                    handoff.attempts.marker_path(data).unlink()
                    changed = True
                elif change == "question":
                    with open(self.file, "a") as note:
                        note.write(f"\n{handoff.QUESTION_SECTION}\n\nContinue?\n")
                    changed = True
            return list(jobs)

        def terminal_read(address):
            nonlocal changed
            result = get(address)
            if scanning and not changed and address == "t1":
                if change == "candidate":
                    core.terminals["t9"]["pid"] += 1
                elif change == "job":
                    jobs.append(dict(pid=42, start=1))
                changed = True
            return result

        with mock.patch.multiple(handoff, long_commands=scan, core_get=terminal_read, alive=lambda *_: True):
            self.assertEqual(self.adopt(core, key), EXIT["close_failed"])
        self.assertTrue(changed)
        self.assertFalse(core.did("kill"))

    def test_adoption_loses_commit_during_last_check(self):
        self.check_late_change("marker")

    def test_adoption_finds_question_added_during_last_check(self):
        self.check_late_change("question")

    def test_adoption_loses_successor_during_old_terminal_read(self):
        self.check_late_change("candidate")

    def test_adoption_finds_job_started_during_old_terminal_read(self):
        self.check_late_change("job")

    def test_adoption_rescans_a_changed_server_child_and_waits_for_its_job(self):
        core = FakeCore(terminal("t1", role="coordinator"))
        agent, server, child = (1234, 11), 1235, 1236
        command = (sys.executable, "-c", "server")
        table = {1234: ("S", 1, 1234, 1234, 11), server: ("S", 1234, server, server, 12),
                 child: ("S", server, server, server, 13)}
        changes = []  # The identity of the listed server child at its next identity read. None: it exited.

        def identity(pid):
            if pid == child and changes:
                table[child] = changes.pop()
            return table.get(pid)

        listdir = os.listdir

        def processes(path):
            return [str(pid) for pid, st in table.items() if st] if path == "/proc" else listdir(path)

        with mock.patch.object(handoff, "agent_process", return_value=agent):
            key = self.uncertain_handoff(core)
            with mock.patch.object(os, "listdir", processes), \
                    mock.patch.multiple(
                        handoff, long_commands=lambda a, **k: self.real_scan(a, me=9999, **k), read_stat=lambda p: table[int(p)],
                        proc_stat=identity, proc_comm=lambda _: "pi", linux_server_commands=lambda _: {command},
                        linux_launch={server: (os.path.realpath(sys.executable), command)}.get,
                        stdio_server_of=lambda *_: True, alive=lambda pid, start: bool(table.get(pid)),
                        fd_target=lambda *_: None, shown_command=lambda *_: "job"):
                changes.append(("S", 1234, child, child, 14))  # Its PID now runs an independent job of the agent.
                self.assertEqual([job["pid"] for job in handoff.scan_jobs(agent)[1]], [child])
                self.assertEqual(self.adopt(core, key), EXIT["close_failed"])
                self.assertFalse(core.did("kill"))
                # The job ended. The next server child exits during its identity read, which leaves no job.
                table[child] = ("S", server, server, server, 15)
                changes.append(None)
                self.assertEqual(self.adopt(core, key), EXIT["done"])
        self.assertEqual({call[1] for call in core.did("kill")}, {"t1"})
        data = handoff.attempts.read_attempt(self.file, key)
        self.assertEqual(handoff.attempts.journal(data), ("recorded", "adopted", "committed"))

    def test_adoption_needs_both_live_generations(self):
        core = FakeCore(terminal("t1", role="coordinator"))
        key = self.uncertain_handoff(core)
        attempts = handoff.attempts
        data = attempts.read_attempt(self.file, key)
        acceptance = attempts.journal_path(self.file).read_bytes().splitlines(keepends=True)[0]
        with mock.patch.object(attempts, "observe", lambda data, pane: core.terminals[pane]):
            for address, field in (("t1", "old"), ("t9", "candidate")):
                # True equals 1. Equality alone cannot reject a malformed live time, even with a valid pin.
                for saved, live, reason in ((1, True, "close_failed"), (True, True, "usage"), (None, None, "usage")):
                    with self.subTest(address=address, saved=saved, live=live), \
                            mock.patch.dict(core.terminals[address], created_ms=live), \
                            mock.patch.dict(data[field], created_ms=saved):
                        attempts.publish(attempts.attempt_path(self.file, key), data)
                        attempts.publish(attempts.marker_path(data), attempts.marker(data, acceptance))
                        report = attempts.report(data)
                        self.assertEqual((report["commitment"], report[field + "_state"]), ("committed", "unknown"))
                        self.assertEqual(self.adopt(core, key), EXIT[reason])
                        self.assertFalse(core.did("kill"))

    def test_herdr1_record_time_cannot_replace_a_terminal_generation(self):
        old, new = "w:old", "w:new"
        saved = dict(pane_id=new, owner_pane_id=old, workspace_id="w", role="coordinator", session="primary",
                     name="new", created_at_epoch=42, handoff_file=self.file, harness="claude")
        _common.write_record(new, saved)
        attempts = handoff.attempts
        cli = mock.patch.multiple(_common, _run_json=herdr1_cli({old: 123, new: 456}),
                                  process_start=lambda pid, running=False: "1")
        cli.start()
        self.addCleanup(cli.stop)
        data = attempts.begin(self.file, "herdr1", "w", old, attempts.herdr_agent(old), "claude", None, 1)
        key = data["attempt"]

        def pane(data, address):
            return dict(pane_id=address, workspace_id="w")

        candidate = attempts.candidate(data, new, "new", pane(data, new), committed=True)
        attempts.save(data, "sending", candidate=candidate, kept=False, recovery_required=False)
        handoff.record_handoff(self.file, old, new, "new", "recorded", attempt=key, commit=data)
        handoff.finish_attempt(data, "unknown")
        with mock.patch.object(attempts, "observe", pane), mock.patch.object(handoff, "herdr") as cli:
            report = attempts.report(data)
            self.assertEqual((report["old_state"], report["candidate_state"]), ("retired", "present"))
            self.assertNotIn("--adopt", report["next"])
            with self.assertRaises(SystemExit) as refusal, contextlib.redirect_stdout(io.StringIO()):
                handoff.adopt(key, dict(backend="herdr1"), new, "w", "claude", saved, attempts.herdr_agent(new))
            self.assertEqual(refusal.exception.code, EXIT["usage"])
            self.assertFalse(any(call.args[:2] == ("pane", "close") for call in cli.call_args_list))

    @full_edition
    def test_herdr1_acceptance_refuses_a_changed_process(self):
        from test_core_ask import AskCase, ask
        old, new = "w:old", "w:new"
        _common.write_record(new, dict(pane_id=new, owner_pane_id=old, workspace_id="w", role="coordinator", name="new",
                                       session="primary", created_at_epoch=42, harness="claude"))
        same, changes = dict(pid=456, start="1"), (dict(pid=457, start="1"), dict(pid=456, start="2"))
        for number, after in enumerate((same, *changes)):  # the same process, another PID, the same PID used again
            with self.subTest(after=after):
                live, pids, sid = dict(same), {new: 456}, f"s-{number}"
                path = AskCase.claude_session(self, sid)
                cli = herdr1_cli(pids, sid)

                def become(process):
                    live.update(process)
                    pids[new] = process["pid"]

                def send(*args, **kwargs):
                    with open(path, "a") as f:
                        for role, key, parent, text in (("user", "a", None, args[3]), ("assistant", "b", "a", MARKER + " x")):
                            f.write(json.dumps(dict(type=role, uuid=key, parentUuid=parent,
                                                    message=dict(role=role, content=text))) + "\n")
                    become(after)

                out = io.StringIO()
                with mock.patch.multiple(_common, _run_json=cli, herdr=lambda *a, **k: cli(["herdr", *a]),
                                         process_start=lambda pid, running=False: live["start"]), \
                        mock.patch.multiple(ask, herdr=send, screen_tail=lambda _: "", require_handoff_ready=lambda *_: None), \
                        mock.patch.dict(os.environ, HERDR_ENV="1", HERDR_PANE_ID=old, HERDR_WORKSPACE_ID="w", HOME=self.home,
                                        CLAUDE_CONFIG_DIR="", XDG_STATE_HOME=""):
                    with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as end:
                        ask.ask_handoff(dict(backend="herdr1"), new, dict(
                            handoff=json.dumps(["claude", None, None]), timeout=5, file=None,
                            text=f"Request {'a' * 32}. Read."))
                    pin = json.loads(out.getvalue())[3]
                    codes = _common.CONTRACT["ask"]["exit"]
                    self.assertEqual((end.exception.code, bool(pin)),
                                     (codes["reply" if after == same else "no_turn"]["code"], after == same))
                    if not pin:
                        continue
                    # The commit guard of the driver reads the same binding again.
                    data = dict(backend="herdr1", old=dict(pane=old), space="w", harness="claude", sid=None, pin=pin)
                    seen = []
                    for process in (same, *changes):
                        become(process)
                        seen.append(handoff.attempts.accepted(data, new))
                    self.assertEqual(seen, [True, False, False])

    @full_edition
    def test_herdr1_only_the_process_that_accepted_can_get_the_work(self):
        from test_core_ask import AskCase, ask
        old, new, attempts = "w:old", "w:new", handoff.attempts
        live, pids = dict(start="1"), {old: 123, new: 456}
        path, cli = AskCase.claude_session(self, "s-one"), herdr1_cli(pids)
        prompts = []

        def become(pid, start):
            pids[new], live["start"] = pid, start

        def pane(data, address):
            return dict(pane_id=address, workspace_id="w")

        for patch in (mock.patch.multiple(_common, _run_json=cli, herdr=lambda *a, **k: cli(["herdr", *a]),
                                          process_start=lambda pid, running=False: live["start"] if pid == pids[new] else "1"),
                      mock.patch.multiple(ask, herdr=lambda *a, **k: prompts.append(a), screen_tail=lambda _: ""),
                      mock.patch.object(attempts, "observe", pane),
                      mock.patch.dict(os.environ, HERDR_ENV="1", HERDR_PANE_ID=old, HERDR_WORKSPACE_ID="w", HOME=self.home,
                                      CLAUDE_CONFIG_DIR="", XDG_STATE_HOME="")):
            patch.start()
            self.addCleanup(patch.stop)
        data = attempts.begin(self.file, "herdr1", "w", old, attempts.herdr_agent(old), "claude", None, 1)
        record = dict(pane_id=new, owner_pane_id=old, workspace_id="w", role="coordinator", session="primary", name="new",
                      created_at_epoch=42, handoff_file=self.file, harness="claude", handoff_attempt=data["attempt"])
        _common.write_record(new, record)
        with open(path, "a") as f:
            f.write(json.dumps(dict(type="user", uuid="a", parentUuid=None, message=dict(role="user", content="x"))) + "\n")
        receiver, _, _ = ask.handoff_receiver(dict(backend="herdr1"), new, "claude", None)
        pin = ask.handoff_binding(receiver, *ask.handoff_snapshot(path)[:2])
        text = f"Request {data['attempt']}. Work."
        attempts.save(data, "sending", candidate=attempts.candidate(data, new, "new", pane(data, new)), pin=pin,
                      work_digest=hashlib.sha256(text.encode()).hexdigest())
        handoff.record_handoff(self.file, old, new, "new", "recorded", attempt=data["attempt"], commit=data)

        def rights():
            return attempts.authorization(new, record, False)

        self.assertEqual(rights(), "authorized")
        for pid, start in ((457, "1"), (456, "2"), (456, None)):  # another process, the PID used again, stopped or gone
            with self.subTest(pid=pid, start=start):
                become(pid, start)
                self.assertEqual(rights(), "unverified")
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as end:
                    ask.ask_handoff(dict(backend="herdr1"), new, dict(handoff=json.dumps(["claude", None, pin]), timeout=5,
                                                                      file=None, text=text))
                self.assertEqual((end.exception.code, prompts), (_common.CONTRACT["ask"]["exit"]["no_turn"]["code"], []))
                self.assertTrue(json.loads(out.getvalue())[2].startswith(handoff.NOT_TYPED), out.getvalue())
        handoff.finish_attempt(data, "delivered")
        become(457, "1")
        self.assertEqual(rights(), "authorized")  # the agent of the owner pane started again after the delivery
        # A receipt of the older form has no start time: its recorded delivery counts, and it gives no right.
        del data["old"]["start"]
        attempts.publish(attempts.attempt_path(self.file, data["attempt"]), data)
        line = attempts.journal_path(self.file).read_bytes().splitlines(keepends=True)[-2]
        attempts.publish(attempts.marker_path(data), attempts.marker(data, line))
        become(456, "1")
        report = attempts.report(data)
        self.assertEqual((report["commitment"], report["delivery"], report["old_state"]), ("committed", "proven", "unknown"))
        self.assertNotIn("pane close", report["next"])
        self.assertEqual(rights(), "unverified")

    def test_reconcile_recovers_the_recorded_wait_and_distinguishes_a_held_send(self):
        old = terminal("t1", role="coordinator")
        core = FakeCore(old)
        key, held = "a" * 16, "b" * 16
        tasks = {k: dict(key=k, pane=pane, space="sp1", role="worker", created_ms=1, deadline=time.time() + 600,
                         owner=dict(address="t1", created_ms=old["created_ms"]), state="sent", attempt=1,
                         send="sent" if k == key else "sending", sent_turn=1 if k == key else None,
                         files=_common.task_files("sp1", k)) for k, pane in ((key, "t2"), (held, "t4"))}
        _common.ledger_update("sp1", lambda data: data["tasks"].update(tasks))
        attempt = self.uncertain_handoff(core)
        _common.ledger_update("sp1", lambda data: data["tasks"].clear())
        with mock.patch.object(handoff.attempts, "observe", lambda data, pane: core.terminals[pane]):
            code, out = self.run_main(handoff, core, core.terminals["t9"],
                                      ["handoff.py", "--reconcile", "--attempt", attempt])
        self.assertEqual(code, EXIT["done"])
        report = json.loads(out)
        watch = load("watch.py")
        command, = report["open_waits"]
        argv = shlex.split(command)
        self.assertEqual(argv[:2], ["python3", watch.__file__])
        self.assertEqual(watch.ledger_opts(argv[2:], ("task", "space"), ("wait_only", "handoff")),
                         dict(task=key, space="sp1", wait_only=True, handoff=True))
        self.assertEqual([task["key"] for task in report["held_sends"]], [held])

    def test_uncertain_send_during_unrelated_pi_turn_keeps_the_caller(self):
        code, killed = self.receipt_case("pi", "unrelated")
        self.assertEqual(killed, [])
        self.assertEqual(code, EXIT["delivery_unconfirmed"])

    def test_competing_turn_before_exact_work_keeps_the_caller(self):
        # A handoff of Pi is the only handoff of the core edition.
        for harness in shipped("pi", "claude", "agy"):
            with self.subTest(harness=harness):
                code, killed = self.receipt_case(harness, "competing")
                self.assertEqual(killed, [])
                self.assertEqual(code, EXIT["delivery_unconfirmed"])

    def test_exact_work_receipt_at_timeout_allows_close(self):
        for harness in shipped("pi", "claude", "agy"):
            with self.subTest(harness=harness):
                self.assertEqual(self.receipt_case(harness, "exact"), (EXIT["done"], ["t1"]))
        code, killed = self.receipt_case(COORDINATOR_HARNESS, "later line")
        self.assertEqual(code, EXIT["not_accepted"])
        self.assertNotIn("t1", killed)

    @full_edition
    def test_a_period_after_the_marker_is_an_acceptance(self):
        self.assertEqual(self.receipt_case("claude", "period"), (EXIT["done"], ["t1"]))
        for case in ("glued", "bare"):
            code, killed = self.receipt_case("claude", case)
            self.assertEqual(code, EXIT["not_accepted"], case)
            self.assertNotIn("t1", killed)

    @full_edition
    def test_pasted_claude_work_allows_close(self):
        self.assertEqual(self.receipt_case("claude", "paste"), (EXIT["done"], ["t1"]))

    @full_edition
    def test_a_row_that_claude_code_writes_itself_is_no_second_input(self):
        for case in ("skill", "picture"):
            self.assertEqual(self.receipt_case("claude", case), (EXIT["done"], ["t1"]), case)
        code, killed = self.receipt_case("claude", "second input")
        self.assertEqual(code, EXIT["not_accepted"])
        self.assertNotIn("t1", killed)

    def test_growing_transcript_with_exact_work_allows_close(self):
        self.assertEqual(self.receipt_case("pi", "growing"), (EXIT["done"], ["t1"]))

    @full_edition
    def test_a_confirmed_handoff_kills_only_the_own_terminal_as_the_last_step(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
        code, scripts = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t1")])
        self.assertFalse(any(c[0] != "get" for c in core.calls[core.calls.index(core.did("kill")[0]) + 1:]))
        self.assertIsNone(_common.read_record("t1"))
        self.assertIn(("t1", "sp1"), [(h.address, h.space) for h in self.helpers if not h.after_kill])

    def link_core(self, core_class=FakeCore):
        """t1 hands off to t9. t5 is a second coordinator of the same space. Task panes link by label or by parent."""
        def task(address, role, link=None, parent=None, space="sp1"):
            t = terminal(address, role=role, space=space)
            if link:
                t["labels"]["skill.coordinator"] = link
            return dict(t, parent=parent)
        coordinator_record("t1")
        return core_class(terminal("t1", role="coordinator"), terminal("t5", role="coordinator"),
                          task("t2", "worker", link="t1"),
                          task("t3", "scout", parent="t1"),
                          task("t3a", "reviewer", parent="t1", space="sp2"),
                          task("t4", "worker", link="t5", parent="t1"),
                          task("t6", "worker", parent="t5"),
                          task("t7", None, parent="t1"),
                          task("otherhost/t2b", "worker", link="t1", parent="t1"))

    @staticmethod
    def link_writes(core):
        return [c for c in core.did("label") if c[2].startswith("skill.coordinator=")]

    @full_edition
    def test_a_handoff_moves_only_the_task_panes_of_the_old_coordinator(self):
        core = self.link_core()
        code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        links = {a: t["labels"].get("skill.coordinator") for a, t in core.terminals.items()}
        self.assertEqual(links, {"t1": None, "t5": None, "t2": "t9", "t3": "t9", "t3a": "t9", "t4": "t5", "t6": None,
                                 "t7": None, "otherhost/t2b": "t1", "t9": None})
        self.assertFalse([c for c in core.did("label") if "/" in c[1]])

    def test_the_new_terminal_names_the_coordinators_before_it(self):
        earlier = [{"address": f"t1{n}", "name": f"proj-coordinator-{n}"} for n in range(20)]
        old = dict(terminal("t1", role="coordinator", name="proj-coordinator-1"), records={
            "desktop-chat": {"app": "claude-code", "title": "s-1", "msg": "/sessions/s-1.jsonl", "state": "idle"}})
        old["labels"]["skill.before"] = json.dumps(earlier)
        coordinator_record("t1")
        core = FakeCore(old)
        self.assertEqual(self.handoff(core)[0], EXIT["done"])
        first, *rest = json.loads(core.terminals["t9"]["labels"]["skill.before"])
        self.assertAlmostEqual(first.pop("until_ms"), time.time() * 1000, delta=60_000)
        self.assertEqual(first, {"address": "t1", "created_ms": old["created_ms"], "name": "proj-coordinator-1",
                                 "app": "claude-code", "session": "s-1", "file": "/sessions/s-1.jsonl"})
        self.assertEqual(rest, earlier[:19])

    def test_a_refused_label_of_the_coordinators_before_keeps_the_handoff(self):
        class Refusing(FakeCore):
            refused = False

            def __call__(self, *args, timeout=None):
                if args[0] == "label" and args[2].startswith("skill.before="):
                    self.refused = True
                    return 1, None, "refused"
                return super().__call__(*args, timeout=timeout)

        coordinator_record("t1")
        core = Refusing(terminal("t1", role="coordinator"))
        self.assertEqual(self.handoff(core)[0], EXIT["done"])
        self.assertTrue(core.refused)

    @full_edition
    def test_no_link_moves_before_the_commit_or_in_a_rollback(self):
        journal = os.path.join(self.home, "handoffs.jsonl")

        class Journaled(FakeCore):
            """Keeps each link write, with the statuses in the journal file at that write."""
            seen = None

            def __call__(self, *args, timeout=None):
                if args[0] == "label" and args[2].startswith("skill.coordinator="):
                    self.seen.append(None)  # the write counts before the read, which raises in "failed commit"
                    try:
                        with open(journal, encoding="utf-8") as f:
                            self.seen[-1] = [json.loads(line)["status"] for line in f]
                    except FileNotFoundError:
                        self.seen[-1] = []
                return super().__call__(*args, timeout=timeout)

        core = self.link_core(Journaled)
        core.seen = []
        code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        self.assertTrue(core.seen)
        self.assertEqual(core.seen, [["recorded"]] * len(core.seen))
        for case, replies, unwritable, want in (("not accepted", ((0, "I read the file."),), False, EXIT["not_accepted"]),
                                                ("failed commit", None, True, EXIT["record_failed"])):
            with self.subTest(case=case):
                if os.path.isfile(journal):
                    os.remove(journal)
                if unwritable:
                    os.mkdir(journal)  # the append of the acceptance fails
                core = self.link_core(Journaled)
                core.seen = []
                code, _ = self.handoff(core, **({"replies": replies} if replies else {}))
                self.assertEqual(code, want)
                self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                self.assertEqual(core.seen, [])
                self.assertEqual(self.link_writes(core), [])

    def test_the_goal_of_the_space_goes_over_only_at_the_commit_with_its_start_time(self):
        record = os.path.join(self.home, "goals", "space-sp1.json")
        held = {"v": 1, "mode": "goal", "text": "ship the release", "state": "active",
                "set_at": "2026-12-20T08:00:00.000Z", "updated_at": "2026-12-20T09:00:00.000Z", "holds": 3,
                "holder": {"session": "pi-1", "terminal": "t1"}, "space": "sp1"}
        # Claude Code: the row of a typed /goal, its command row, an evaluation, and the copy after a compaction.
        rows = [{"type": "attachment", "timestamp": "2026-12-21T10:00:00.000Z",
                 "attachment": {"type": "goal_status", "met": False, "sentinel": True, "condition": "ship it"}},
                {"type": "user", "timestamp": "2026-12-21T10:00:00.000Z", "message": {"role": "user", "content":
                 "<command-name>/goal</command-name>\n<command-message>goal</command-message>\n<command-args>ship it</command-args>"}},
                {"type": "attachment", "timestamp": "2026-12-21T11:00:00.000Z",
                 "attachment": {"type": "goal_status", "met": False, "condition": "ship it", "reason": "not yet"}},
                {"type": "attachment", "timestamp": "2026-12-21T12:00:00.000Z",
                 "attachment": {"type": "goal_status", "met": False, "sentinel": True, "condition": "ship it"}}]
        # An own /goal that ended before the record came does not clear the record.
        old = [{"type": "attachment", "timestamp": "2026-12-19T10:00:00.000Z",
                "attachment": {"type": "goal_status", "met": False, "sentinel": True, "condition": "old"}},
               {"type": "attachment", "timestamp": "2026-12-19T11:00:00.000Z",
                "attachment": {"type": "goal_status", "met": True, "condition": "old", "reason": "done"}}]
        for case, harness, before, lines, want in (row for row in (
                ("pi record", "pi", held, [], ("ship the release", "2026-12-20T08:00:00.000Z")),
                ("claude transcript", "claude", None, rows, ("ship it", "2026-12-21T10:00:00.000Z")),
                ("claude record after an ended /goal", "claude", held, old, ("ship the release", "2026-12-20T08:00:00.000Z")))
                if row[1] in _common.EDITION_HARNESSES):
            for outcome, replies, code in (("rollback", ((0, "I read the file."),), EXIT["not_accepted"]),
                                           ("commit", None, EXIT["done"])):
                with self.subTest(case=case, outcome=outcome):
                    for path in (record, os.path.join(self.home, "handoffs.jsonl")):
                        if os.path.exists(path):
                            os.remove(path)
                    if before:
                        os.makedirs(os.path.dirname(record), exist_ok=True)
                        with open(record, "w", encoding="utf-8") as f:
                            json.dump(before, f)
                    with open(self.transcript, "w", encoding="utf-8") as f:
                        f.write("".join(json.dumps(row) + "\n" for row in lines))
                    coordinator_record("t1", harness=harness)
                    core = FakeCore(terminal("t1", role="coordinator"))
                    code_now, _ = self.handoff(core, extra=("--harness", COORDINATOR_HARNESS),
                                               **({"replies": replies} if replies else {}))
                    self.assertEqual(code_now, code, self.last_out)
                    after = None
                    if os.path.exists(record):
                        with open(record, encoding="utf-8") as f:
                            after = json.load(f)
                    if outcome == "rollback":
                        self.assertEqual(after, before)  # the old coordinator keeps it, and no one else holds it
                        continue
                    self.assertEqual((after["text"], after["set_at"], after["state"]), (*want, "active"))
                    self.assertEqual(after["holder"]["terminal"], "t9")
                    self.assertTrue(any(target == "t9" and want[0] in prompt for target, prompt in self.sent[1:]))

    @full_edition
    def test_no_goal_is_lost_replaced_or_changed_without_a_message(self):
        """The own /goal of the old coordinator t1 against the record of the space, at a handoff to t9."""
        record = os.path.join(self.home, "goals", "space-sp1.json")
        os.mkdir(os.path.dirname(record))
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t3", role="coordinator"))
        early, late = "2026-12-19T10:00:00.000Z", "2026-12-21T10:00:00.000Z"

        def goal(at):
            return {"type": "attachment", "timestamp": at,
                    "attachment": {"type": "goal_status", "met": False, "sentinel": True, "condition": "own goal"}}
        clear = {"type": "user", "message": {"role": "user", "content": "<command-name>/goal</command-name>\n"
                 "<command-message>goal</command-message>\n<command-args>clear</command-args>"}}
        long = "/goal own goal " + "a " * 1500 + "never push " + "b " * 1500
        full = {"type": "USER_INPUT", "step_index": 1, "created_at": late, "source": "USER", "status": "DONE",
                "content": f"<USER_REQUEST>\n{long}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n/goal is a [Slash Command]:\n"
                           "</ADDITIONAL_METADATA>"}

        def cut(row):
            text = row["content"]
            return dict(row, truncated_fields=["content"], content=text[:2048]
                        + f"\n<truncated {len(text) - 4096} bytes>\n" + text[-2048:])
        whole = long[len("/goal "):].strip()
        before = dict(full, step_index=0, created_at=early, content=full["content"].replace(long, "/goal earlier"))
        # The metadata fills the kept end of the row: the cut row has no closing tag and no note.
        wide = dict(full, content=full["content"].replace("Command]:\n", "Command]:\n" + "m" * 2500))
        for case, harness, holder, rows, full_log, want, state, named in (
                ("another live holder", "claude", "t3", [goal(late)], [], ("space goal", "t3"), "behind",
                 ("own goal", "space goal")),
                ("the new pane holds the record", "claude", "t9", [goal(late)], [], ("space goal", "t9"), "behind",
                 ("own goal", "space goal")),
                ("a gone holder", "claude", "t0", [goal(late)], [], ("own goal", "t9"), "own", ("space goal",)),
                ("a later own goal", "claude", "t1", [goal(late)], [], ("own goal", "t9"), "own", ("space goal",)),
                ("an earlier own goal", "claude", "t1", [goal(early)], [], ("space goal", "t9"), "behind",
                 ("own goal", "space goal")),
                ("a quoted clear", "claude", "t1", [goal(late), dict(clear, origin={"kind": "human"})], [],
                 ("own goal", "t9"), "own", ()),
                ("a typed clear", "claude", "t1", [goal(late), clear], [], ("space goal", None), "none", ()),
                ("a cut row with its full row", "agy", "t1", [cut(full)], [full], (whole, "t9"), "own", ("space goal",)),
                ("a cut row alone", "agy", "t1", [cut(full)], [], ("space goal", "t1"), "failed", ("warning",)),
                ("long metadata after an earlier goal", "agy", "t1", [before, cut(wide)], [before, wide], (whole, "t9"),
                 "own", ("space goal",)),
                ("long metadata with no full row", "agy", "t1", [before, cut(wide)], [], ("space goal", "t1"), "failed",
                 ("warning",))):
            with self.subTest(case=case):
                with open(record, "w", encoding="utf-8") as f:
                    json.dump({"v": 1, "mode": "goal", "text": "space goal", "state": "active", "set_at": early,
                               "updated_at": "2026-12-20T09:00:00.000Z", "holds": 0, "space": "sp1",
                               "holder": {"session": "s", "terminal": holder}}, f)
                for path, lines in ((self.transcript, rows),
                                    (os.path.join(self.home, "transcript_full.jsonl"), full_log)):
                    with open(path, "w", encoding="utf-8") as f:
                        f.write("".join(json.dumps(row) + "\n" for row in lines))
                out, data = io.StringIO(), dict(old=dict(pane="t1"), candidate=dict(pane="t9"), space="sp1", sid=None)
                with mock.patch.object(_common, "hc", core), contextlib.redirect_stdout(out):
                    handoff.carry_goal(True, data, harness, (1,))
                self.assertEqual(data["goal"], state)
                note = handoff.attempts.goal_note(data)  # the field of --reconcile and --adopt
                self.assertEqual(bool(note), state in ("behind", "failed", "own"))
                self.assertNotIn("own goal", note)
                if state == "behind":
                    self.assertIn("/goal clear", note)
                with open(record, encoding="utf-8") as f:
                    after = json.load(f)
                self.assertEqual(after["text"], want[0])
                if want[1]:
                    self.assertEqual((after["state"], after["holder"]["terminal"]), ("active", want[1]))
                else:
                    self.assertEqual(after["state"], "cleared")
                for text in named:
                    self.assertIn(text, out.getvalue())

    @full_edition
    def test_a_fault_after_the_commit_still_carries_the_goal_and_names_a_failure(self):
        real, reader = handoff.record_handoff, sys.modules["harness_claude"]

        def commits_then_fails(*args, **kwargs):
            real(*args, **kwargs)
            raise OSError("the journal close failed")
        for transcript, holder, saved in ((self.transcript, "t9", "own"), (None, None, "failed")):
            with self.subTest(transcript=bool(transcript)):
                for path in ("handoffs.jsonl", "goals/space-sp1.json"):
                    if os.path.exists(os.path.join(self.home, path)):
                        os.remove(os.path.join(self.home, path))
                with open(self.transcript, "w", encoding="utf-8") as f:
                    f.write(json.dumps({"type": "attachment", "timestamp": "2026-12-21T10:00:00.000Z", "attachment": {
                        "type": "goal_status", "met": False, "sentinel": True, "condition": "own goal"}}) + "\n")
                coordinator_record("t1", harness="claude")
                core = FakeCore(terminal("t1", role="coordinator"))
                with mock.patch.object(handoff, "record_handoff", commits_then_fails), \
                        mock.patch.object(reader, "goal_transcript", lambda pid: transcript):
                    code, _ = self.handoff(core, extra=("--harness", "claude"))
                self.assertEqual(code, EXIT["send_failed"])
                self.assertEqual(len(self.sent), 1)  # the acceptance only: no work goes out twice
                record = os.path.join(self.home, "goals", "space-sp1.json")
                if holder:
                    with open(record, encoding="utf-8") as f:
                        self.assertEqual(json.load(f)["holder"]["terminal"], holder)
                with open(os.path.join(self.home, "handoffs.jsonl")) as f:
                    key = json.loads(f.readline())["attempt"]
                attempt = handoff.attempts.read_attempt(self.file, key)
                self.assertEqual(attempt["goal"], saved)
                report = handoff.attempts.report(attempt)
                self.assertIn(report["goal"], self.last_out)
                self.assertNotIn("own goal", json.dumps(report))

    @full_edition
    def test_a_failed_or_slow_link_write_keeps_the_handoff_result(self):
        class Refusing(FakeCore):
            answer, timeouts = None, []

            def __call__(self, *args, timeout=None):
                if args[0] == "label" and args[2].startswith("skill.coordinator="):
                    self.calls.append(args)
                    self.timeouts.append(timeout)
                    if isinstance(self.answer, Exception):
                        raise self.answer
                    return self.answer
                return super().__call__(*args, timeout=timeout)

        for case, answer, seconds in (("refused", (1, None, "failed"), 10), ("timed out", (124, None, "timeout"), 10),
                                      ("broken", RuntimeError("boom"), 10), ("no time left", None, 0)):
            with self.subTest(case=case):
                core = self.link_core(Refusing)
                core.answer, core.timeouts = answer, []
                with mock.patch.object(_common, "LINK_MOVE_SECONDS", seconds):
                    code, _ = self.handoff(core)
                self.assertEqual(code, EXIT["done"])
                second = f"Continue the work of the handoff file {self.file}."
                self.assertTrue(any(target == "t9" and second in prompt for target, prompt in self.sent), self.sent)
                self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t1")])
                self.assertIsNone(_common.read_record("t1"))
                self.assertTrue(all(0 < t <= 10 for t in core.timeouts), core.timeouts)
                if not seconds:
                    self.assertEqual(self.link_writes(core), [])

    @full_edition
    def test_a_second_prompt_that_was_sent_and_then_met_a_question_kills_the_own_terminal(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
        blocked = _common.CONTRACT["ask"]["blocked_line_prefix"] + " the target stopped on a question or an approval."
        code, _ = self.handoff(core, replies=((0, f"{MARKER} first step"), (4, blocked)))
        self.assertEqual(code, EXIT["done"])
        self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t1")])
        with open(os.path.join(self.home, "handoffs.jsonl"), encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["status"] for line in f], ["recorded", "delivered"])

    @full_edition
    def test_no_job_preserves_exit_hooks_and_retries_only_after_failure(self):
        for refused in (False, True):
            with self.subTest(refused=refused):
                coordinator_record("t1")
                core = FailingCore(terminal("t1", role="coordinator"), fail="kill" if refused else None,
                                   answer=(1, None, "refused"))
                def stop(_):
                    self.assertTrue(core.did("kill"))
                    return True
                with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda *_, **__: [],
                                         start_watchdog=lambda *a: object()), \
                        mock.patch.object(handoff, "release_watchdog", return_value=True) as retry, \
                        mock.patch.object(handoff, "freeze", side_effect=stop) as freeze:
                    code, _ = self.handoff(core)
                self.assertEqual(code, EXIT["close_failed"] if refused else EXIT["done"])
                self.assertEqual((freeze.called, retry.called), (refused, refused))

    @full_edition
    def test_a_failed_kill_of_the_own_terminal_never_restores_its_authority(self):
        for case, answer in (("exit 1", (1, None, "kill failed")),
                             ("an error object", (0, {"error": {"kind": "io"}}, "kill failed"))):
            with self.subTest(case=case), mock.patch.object(handoff, "WATCHDOG_READY_SECONDS", 0.05):
                coordinator_record("t1")
                core = FailingCore(terminal("t1", role="coordinator"), terminal("t2"), fail="kill", answer=answer)
                code, _ = self.handoff(core)
                self.assertEqual(code, EXIT["close_failed"])
                self.assertEqual([c[1] for c in core.did("kill")], ["t1", "t1"])
                self.assertIsNone(_common.read_record("t1"))
                self.assertFalse(core.did("run"))

    def test_close_previous_never_retries_a_kill_after_the_caller_identity_changes(self):
        old = dict(terminal("t1", role=handoff.RETIRED_ROLE), pid=123)
        for case, changed in (
                ("pid", dict(old, pid=124)),
                ("created_ms", dict(old, created_ms=old["created_ms"] + 1)),
                ("role", dict(old, labels=dict(old["labels"], **{"skill.role": "worker"}))),
                ("missing_role", dict(old, labels={"herdr.space": "sp1", "herdr.tab": "tb1"}))):
            with self.subTest(case=case), mock.patch.object(handoff, "start_removal"), \
                    mock.patch.object(handoff, "start_watchdog") as sw, \
                    mock.patch.object(handoff, "core_get", side_effect=[("ok", old), ("ok", changed)]), \
                    mock.patch.object(handoff, "hc", return_value=(5, None, "unknown")) as kill:
                with self.assertRaises(SystemExit) as exc:
                    handoff.close_previous({"backend": "core", "record": old}, "t1", "sp1", "t9", outcome=b"D")
                self.assertEqual(exc.exception.code, EXIT["close_failed"])
                kill.assert_called_once_with("kill", "t1", "--json", timeout=30)
                sw.assert_not_called()

    def test_the_helper_removes_only_a_finished_coordinator_terminal_of_the_space(self):
        def fin(**kw):
            return dict(terminal("t1", state="finished", **kw), pid=1234)
        for case, t, extra, want in (
                ("a live coordinator terminal", dict(terminal("t1", role="coordinator"), pid=1234), {}, []),
                ("a finished coordinator terminal of another space", fin(space="sp2", role="coordinator"), {}, []),
                ("a finished worker terminal", fin(role="worker"), {}, []),
                ("a finished terminal with no role", fin(), {}, []),
                ("missing pid refuses removal", terminal("t1", state="finished", role="coordinator"), {}, []),
                ("changed pid refuses removal", fin(role="coordinator"), {"pid": 9999}, []),
                ("changed created_ms refuses removal", fin(role="coordinator"), {"created_ms": 1}, []),
                ("a finished coordinator terminal of the space", fin(role="coordinator"), {}, [("rm", "t1")]),
                ("a finished retired coordinator terminal of the space", fin(role=handoff.RETIRED_ROLE), {}, [("rm", "t1")])):
            with self.subTest(case=case):
                self.assertEqual(self.removed(FakeCore(t), "t1", **extra), want)

    @full_edition
    def test_the_new_coordinator_starts_in_the_start_folder_of_the_terminal_not_in_the_folder_of_the_shell(self):
        # The shell of the caller is in a subfolder; the terminal started in /work/proj (`cwd` of `hc get`).
        for cwd, want in (("/work/proj", "/work/proj"),
                          (None, "/work/proj/packages")):  # no start folder in the record: os.getcwd() stays
            with self.subTest(cwd=cwd):
                coordinator_record("t1")
                me = terminal("t1", role="coordinator")
                me["cwd"] = cwd
                with mock.patch.object(handoff.os, "getcwd", return_value="/work/proj/packages"):
                    code, _ = self.handoff(FakeCore(me, terminal("t2")))
                self.assertEqual(code, EXIT["done"])
                cmd = self.spawns[-1]
                self.assertEqual(cmd[cmd.index("--cwd") + 1], want)

    @full_edition
    def test_a_handoff_from_a_hand_opened_terminal_starts_in_the_folder_of_the_agent(self):
        # The owner opened a shell in /work/proj, went to another folder and started the agent there.
        coordinator_record("t1")
        me = dict(terminal("t1", role="coordinator"), argv=["/bin/bash"], pid=4242)
        with mock.patch.object(handoff, "agent_folder", lambda root: {4242: "/work/agent"}.get(root)):
            code, _ = self.handoff(FakeCore(me, terminal("t2")))
        self.assertEqual(code, EXIT["done"])
        cmd = self.spawns[-1]
        self.assertEqual(cmd[cmd.index("--cwd") + 1], "/work/agent")

    @full_edition
    def test_a_handoff_to_claude_in_a_folder_without_trust_changes_nothing(self):
        coordinator_record("t1")
        me = dict(terminal("t1", role="coordinator"), cwd=os.path.join(self.home, "new"))
        with open(os.path.join(self.home, ".claude.json"), "w") as f:
            json.dump({"projects": {}}, f)
        with open(self.file) as f:
            before = f.read()
        core = FakeCore(me)
        with mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR="", CLAUDE_CODE_SANDBOXED=""):
            code, calls = self.handoff(core)
        self.assertEqual((code, calls, self.spawns), (EXIT["usage"], [], []))
        with open(self.file) as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(core.terminals["t1"]["labels"]["skill.role"], "coordinator")
        self.assertEqual(_common.read_record("t1")["role"], "coordinator")

    def test_a_background_claude_handoff_starts_in_the_agent_folder(self):
        # The owner changed folders after opening the shell. Neither the shell nor the daemon started in the repo.
        repo = os.path.join(self.home, "repo")
        host = os.path.join(self.home, "pty")
        os.mkdir(repo)
        os.mkdir(host)
        record = dict(terminal("t1"), argv=["/bin/bash"], pid=41, cwd="/work/shell")
        found = {"backend": "core", "record": record}
        # PID: (comm, command, cwd). Each process is the parent of the next one.
        chain = {
            41: ("bash", "/bin/bash", record["cwd"]),
            42: ("claude", "claude", repo),
            43: ("claude", "claude daemon run", self.home),
            44: ("2.1.346", "claude bg-pty-host", host),
            45: ("2.1.346", "claude bg-spare", repo),
            46: ("python3", "python3 handoff.py", "/work/subfolder"),
        }

        def proc_file(path, *args, **kwargs):
            pid, field = path.split("/")[-2:]
            name, command, _ = chain[int(pid)]
            if field == "comm":
                return io.StringIO(name + "\n")
            return io.BytesIO(("\0".join(command.split()) + "\0").encode())

        with mock.patch.object(handoff, "open", proc_file, create=True), \
                mock.patch.object(handoff, "parent_pid", lambda pid: pid - 1), \
                mock.patch.object(os, "getpid", return_value=46), \
                mock.patch.object(os, "readlink", lambda path: chain[int(path.split("/")[-2])][2]):
            self.assertEqual(handoff.start_folder(found, "t1"), repo)
            # Without a known agent, stop at the host instead of taking a folder from either outer Claude.
            chain[45] = ("2.1.346", "claude unknown", repo)
            self.assertEqual(handoff.start_folder(found, "t1"), record["cwd"])

    def test_a_failed_list_of_the_terminals_starts_nothing(self):
        coordinator_record("t1")
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        core = FailingCore(terminal("t1", role="coordinator"), terminal("t2"), fail="ls", answer=(1, None, "ls failed"))
        code, scripts = self.handoff(core)
        self.assertEqual(code, EXIT["usage"])
        self.assertEqual(scripts, [])
        self.assertEqual((core.did("run"), core.did("kill")), ([], []))
        with open(self.file, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    @full_edition
    def test_a_start_prompt_without_the_marker_rolls_back_only_the_candidate(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
        code, _ = self.handoff(core, replies=((0, "I read the file."),))
        self.assertEqual(code, EXIT["not_accepted"])
        self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t9")])
        self.assertIsNotNone(_common.read_record("t1"))
        self.assertEqual(self.helpers, [])

    @full_edition
    def test_spawn_failure_with_a_pane_id_rolls_it_back_before_sending_any_prompt(self):
        coordinator_record("t1")
        candidate = json.dumps({"pane_id": "t9", "name": "candidate"})
        marker = _common.CONTRACT["spawn"]["started_line_prefix"] + candidate
        # The file that started this coordinator, with its role models: the old coordinator keeps them.
        with open(self.file, "a", encoding="utf-8") as f:
            f.write(handoff.roles_section([("worker", "pi", "example/model", None, None)]))
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        for rc, stdout, stderr in ((1, candidate, "role prompt not confirmed"), (-9, "", marker), (0, "", marker)):
            with self.subTest(rc=rc):
                core = FakeCore(terminal("t1", role="coordinator"))

                def spawn(cmd, **kwargs):
                    core.terminals["t9"] = dict(terminal("t9", role="coordinator", name="candidate"), parent="t1", pid=4242)
                    coordinator_record("t9", name="candidate", owner_pane_id="t1", self=False,
                                       handoff_attempt=cmd[cmd.index("--handoff-attempt") + 1],
                                       harness="agy", handoff_file=self.file)
                    return types.SimpleNamespace(returncode=rc, stderr=stderr, stdout=stdout)

                with mock.patch.object(handoff, "launch", side_effect=spawn) as run:
                    code, out = self.run_main(handoff, core, core.terminals["t1"],
                                              ["handoff.py", "--file", self.file, "--harness", "agy"])
                self.assertEqual((code, run.call_count), (EXIT["spawn_failed"], 1), out)
                self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                self.assertIsNone(_common.read_record("t9"))
                self.assertIsNotNone(_common.read_record("t1"))
                with open(self.file, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)

    @full_edition
    def test_a_launch_that_fails_with_no_pane_id_gives_back_the_old_role_models(self):
        coordinator_record("t1")
        with open(self.file, "a", encoding="utf-8") as f:
            f.write(f"\n{handoff.ROLES_SECTION}\n\n- worker: `--harness pi --model example/model`\n")
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        core = FakeCore(terminal("t1", role="coordinator"))
        failed = types.SimpleNamespace(returncode=2, stdout="", stderr="")
        with mock.patch.object(handoff, "launch", return_value=failed):
            code, out = self.run_main(handoff, core, core.terminals["t1"],
                                      ["handoff.py", "--file", self.file, "--roles", "worker:claude2:model-a:medium"])
        self.assertEqual(code, EXIT["spawn_failed"], out)
        with open(self.file, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def coordinator_choice(self):
        """The coordinator choice that the next coordinator reads from the handoff file, or None."""
        with open(self.file, encoding="utf-8") as f:
            return (handoff.readers_of(f.read())[0] or {}).get("coordinator")

    def coordinator_handoffs(self, models=None):
        """(run, in_force) with the model table of test_model_table: `run` hands off and gives (exit code, the launch
        as spawn.py resolves the command of its child, the choice in the file); `in_force` gives the next caller a
        handoff file with the choice `inputs`."""
        import spawn
        import test_model_table
        config = os.path.join(self.home, "config", "herdr-skill")
        test_model_table.write(os.path.join(config, "model-table.json"), test_model_table.TABLE)
        if models:
            test_model_table.write(os.path.join(config, "models.json"), {"roles": {"coordinator": {"pi": models}}})
        for patch in (mock.patch("spawn.resolve_pi_model", side_effect=lambda model, **_: model),
                      mock.patch.dict(os.environ, HOME=self.home, XDG_CONFIG_HOME=os.path.join(self.home, "config"))):
            patch.start()
            self.addCleanup(patch.stop)
        with open(os.path.join(os.path.dirname(handoff.HERE), "roles.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        source = os.path.join(self.home, "in-force.md")

        def in_force(inputs):
            with open(source, "w", encoding="utf-8") as f:
                f.write(f"# H\n\n{handoff.ROLES_SECTION}\n\n- coordinator: `{inputs}`\n")

        def run(*extra):
            coordinator_record("t1", harness="pi", **({"handoff_file": source} if os.path.exists(source) else {}))
            self.spawns = []
            code, _ = self.handoff(FakeCore(terminal("t1", role="coordinator")), extra=extra)
            if not self.spawns:
                return code, None, self.coordinator_choice()
            opts, _ = spawn.parse(self.spawns[-1][2:])
            with mock.patch.object(spawn, "TABLE", handoff.owner_table()):
                launch = spawn.resolve(spawn.apply_table(opts), cfg)
            return code, spawn.effective(launch), self.coordinator_choice()
        return run, in_force

    def test_the_coordinator_choice_of_the_owner_holds_for_each_later_handoff(self):
        run, _ = self.coordinator_handoffs()
        target = ("--harness", "pi", "--model", "quick", "--thinking", "high")
        launch, choice = ("pi", None, "prov-2/model-q", "high"), {"harness": "pi", "model": "quick", "thinking": "high"}
        # A target that the coordinator chose alone is no choice of the owner.
        self.assertEqual(run(*target), (EXIT["done"], launch, None), self.last_out)
        # The words of the owner make it the choice, and spawn.py gets them for its record.
        self.assertEqual(run(*target, "--owner-word", "take quick high"), (EXIT["done"], launch, choice), self.last_out)
        self.assertIn("take quick high", self.spawns[-1])
        # The next coordinator: its record names the handoff file that this handoff wrote.
        shutil.copy(self.file, os.path.join(self.home, "in-force.md"))
        # Another target starts nothing and changes nothing.
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        self.assertEqual(run("--harness", "pi", "--model", "prov-1/other", "--thinking", "high")[:2],
                         (EXIT["usage"], None), self.last_out)
        with open(self.file, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        # No target takes the choice, and the choice goes on to the coordinator after it.
        self.assertEqual(run(), (EXIT["done"], launch, choice), self.last_out)

    def test_the_words_for_a_job_choose_no_target(self):
        run, in_force = self.coordinator_handoffs()
        job = {"pid": 555, "start": 77, "started": "test", "command": "build", "out": [], "plan": "gate"}
        jobs = ("--allow-jobs", "555", "--owner-word", "let the build end")
        target = ("--harness", "pi", "--model", "quick", "--thinking", "low")
        launch = ("pi", None, "prov-2/model-q", "low")
        with mock.patch.object(handoff, "scan_jobs", return_value=("jobs_found", [job], "")):
            self.assertEqual(run(*target, *jobs), (EXIT["done"], launch, None), self.last_out)
            in_force("--harness pi --model quick --thinking high")
            self.assertEqual(run(*target, *jobs)[:2], (EXIT["usage"], None), self.last_out)
            self.assertEqual(run(*target, *jobs, "--target-word", "take quick low"),
                             (EXIT["done"], launch, {"harness": "pi", "model": "quick", "thinking": "low"}), self.last_out)

    def test_a_value_that_the_owner_did_not_give_is_no_part_of_the_choice(self):
        run, in_force = self.coordinator_handoffs(models={"model": "quick", "thinking": "low"})
        launch = ("pi", None, "prov-2/model-q", "low")  # the level of models.json, not of the older choice
        in_force("--harness pi --model prov-1/old --thinking high")
        self.assertEqual(run("--harness", "pi", "--model", "quick", "--owner-word", "pi quick"),
                         (EXIT["done"], launch, {"harness": "pi", "model": "quick"}), self.last_out)
        os.unlink(os.path.join(self.home, "in-force.md"))
        self.assertEqual(run("--harness", "pi", "--owner-word", "pi"), (EXIT["done"], launch, None), self.last_out)

    def test_a_choice_that_changes_in_the_job_wait_stops_the_older_target(self):
        run, in_force = self.coordinator_handoffs()
        in_force("--harness pi --model quick --thinking high")

        def scan(*_, **__):
            in_force("--harness pi --model quick --thinking low")
            return "no_jobs", [], ""
        with mock.patch.object(handoff, "scan_jobs", side_effect=scan):
            self.assertEqual(run("--model", "quick", "--thinking", "high"), (EXIT["usage"], None, None), self.last_out)

    def test_a_table_name_of_a_harness_outside_the_kit_edition_gives_a_pi_successor_no_choice(self):
        # The core edition starts pi only (_common.EDITION_HARNESSES; here set so in each kit edition). The Pi successor
        # could not start a worker of the agy or claude row: the handoff refuses the choice before it changes the file
        # or calls spawn.py or ask.py. A choice of a pi row starts the successor.
        import test_model_table
        test_model_table.write(os.path.join(self.home, "config", "herdr-skill", "model-table.json"),
                               test_model_table.TABLE)
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        successor = ("--harness", "pi", "--model", "prov-1/model-q", "--roles")
        for part, want in (("worker:agy:slug:medium", EXIT["usage"]), ("worker:claude:deep:medium", EXIT["usage"]),
                           ("worker:pi:quick:medium", EXIT["done"])):
            with self.subTest(part=part), mock.patch.object(_common, "EDITION_HARNESSES", ("pi",)):
                coordinator_record("t1", harness="pi")
                code, calls = self.handoff(FakeCore(terminal("t1", role="coordinator")), extra=(*successor, part))
                self.assertEqual(code, want, self.last_out)
                if want == EXIT["usage"]:
                    self.assertEqual(calls, [])
                    with open(self.file, encoding="utf-8") as f:
                        self.assertEqual(f.read(), before)
                else:
                    # The successor that starts is the Pi successor of the arguments.
                    cmd = self.spawns[-1]
                    self.assertEqual((cmd[cmd.index("--harness") + 1], cmd[cmd.index("--model") + 1]),
                                     ("pi", "prov-1/model-q"))

    def test_a_harness_outside_the_kit_edition_starts_no_successor(self):
        # The core edition starts pi only (_common.EDITION_HARNESSES; here set so in each kit edition). A claude or agy
        # successor, a claude account and a --roles part of claude or agy exit with usage before the file changes and
        # before any spawn.py or ask.py call; so does a successor that would keep the harness of a claude coordinator.
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        for case, own, extra in (("--harness claude", "pi", ("--harness", "claude", "--model", "m")),
                                 ("--harness agy", "pi", ("--harness", "agy", "--model", "m")),
                                 ("--account", "pi", ("--harness", "pi", "--model", "prov-1/model-q", "--account", "2")),
                                 ("--roles claude", "pi", ("--harness", "pi", "--model", "prov-1/model-q",
                                                           "--roles", "worker:claude:model-a")),
                                 ("--roles claude2", "pi", ("--harness", "pi", "--model", "prov-1/model-q",
                                                            "--roles", "worker:claude2:model-a")),
                                 ("--roles agy", "pi", ("--harness", "pi", "--model", "prov-1/model-q",
                                                        "--roles", "worker:agy:model-a")),
                                 ("the harness of a claude coordinator", "claude", ("--model", "m"))):
            with self.subTest(case=case), mock.patch.object(_common, "EDITION_HARNESSES", ("pi",)):
                coordinator_record("t1", harness=own)
                code, calls = self.handoff(FakeCore(layout_terminal("t1", role="coordinator")), extra=extra)
                self.assertEqual((code, calls), (EXIT["usage"], []), self.last_out)
                with open(self.file, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)

    @full_edition
    def test_failed_commit_restores_only_after_verified_candidate_exit(self):
        for closed in (True, False):
            with self.subTest(closed=closed):
                coordinator_record("t1")
                core = LayoutCore(terminal("t1", role="coordinator"))  # kill returns while the candidate is still live
                def finish(_):
                    self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                    core.terminals["t9"]["state"] = "finished"
                # Only the module of handoff.py gets this clock: subprocess.wait sleeps too, before the kill.
                clock = mock.Mock(wraps=time)
                clock.sleep.side_effect = finish
                def refuse(*_, **kw):
                    self.assertIsNone(_common.core_role(core.terminals["t1"]))
                    self.assertIsNone(_common.read_record("t1"))
                    raise OSError("full")
                with mock.patch.object(handoff, "record_handoff", side_effect=refuse), \
                        mock.patch.object(handoff, "ROLLBACK_SECONDS", 10 if closed else 0), \
                        mock.patch.object(handoff, "time", clock):
                    code, calls = self.handoff(core)
                self.assertEqual((code, calls.count("ask.py")), (EXIT["record_failed"], 1))
                self.assertEqual(_common.core_role(core.terminals["t1"]), "coordinator" if closed else None)
                self.assertEqual(bool(_common.read_record("t1")), closed)
                self.assertEqual([c[1] for c in core.did("kill")], ["t9"])

    @full_edition
    def test_the_owner_word_allows_named_jobs_and_no_other(self):
        allow = ("--allow-jobs", "555", "--owner-word", "let it end")
        ready = mock.Mock()
        ready.poll.return_value = None
        # (case, plan of the job, arguments, the result of start_watchdog, exit code, a launch happened)
        for case, plan, extra, watch, code_expected, launched in (
                ("no owner word", "gate", ("--allow-jobs", "555"), None, EXIT["usage"], False),
                ("a blank owner word", "gate", ("--allow-jobs", "555", "--owner-word", " "), None, EXIT["usage"],
                 False),
                ("an owner word alone", "gate", ("--owner-word", "let it end", "--job-wait", "1"), None,
                 EXIT["jobs_running"], False),
                ("a PID that the scan does not list", "gate", ("--allow-jobs", "556", "--owner-word", "let it end"),
                 None, EXIT["usage"], False),
                ("a PID that is no number of a process", "gate",
                 ("--allow-jobs", "5" * 5000, "--owner-word", "let it end"), None, EXIT["usage"], False),
                # A ready watchdog keeps a file-output job after the handoff; the owner word would let it end with the
                # pane.
                ("a PID of a job that the watchdog keeps", "free", allow, ready, EXIT["usage"], False),
                ("not allowed", "gate", ("--job-wait", "1"), None, EXIT["jobs_running"], False),
                ("allowed", "gate", allow, None, 0, True),
                # No ready watchdog: the fallback wait gate lists the file-output job, and its retry passes.
                ("the PID of the refusal of the fallback wait gate", "free", allow, None, 0, True)):
            with self.subTest(case=case):
                job = dict(pid=555, start=77, started="test", command="build", out=[], plan=plan)
                coordinator_record("t1")
                core = FakeCore(terminal("t1", role="coordinator"))
                with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda *_, **__: [job],
                                         alive=lambda *_: True, start_watchdog=lambda *a, **k: watch):
                    code, calls = self.handoff(core, extra=extra)
                self.assertEqual((code, "spawn.py" in calls), (code_expected, launched))

    @full_edition
    def test_interrupt_before_acceptance_aborts_watch_and_restores_previous(self):
        coordinator_record("t1")
        saved = _common.read_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"))
        job = dict(pid=555, start=77, started="test", command="build", out=[], plan="free")
        watch = mock.Mock()
        watch.poll.return_value = None
        def interrupt(*_, **kw):
            self.assertIsNone(_common.read_record("t1"))
            raise KeyboardInterrupt
        with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda *_, **__: [job],
                                 alive=lambda *_: True, start_watchdog=lambda *a, **kw: watch, record_handoff=interrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.handoff(core)
        self.assertTrue(watch.stdin.close.called)
        self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
        self.assertIsNone(_common.read_record("t9"))
        self.assertEqual(_common.read_record("t1"), saved)
        self.assertEqual(_common.core_role(core.terminals["t1"]), "coordinator")

    @full_edition
    def test_applied_retirement_with_unconfirmed_reply_restores_previous(self):
        class LostVerification(FakeCore):
            def __call__(self, *args, timeout=None):
                result = super().__call__(*args, timeout=timeout)
                if args[:3] == ("label", "t1", f"skill.role={handoff.RETIRED_ROLE}"):
                    self.timeout_get.add("t1")
                elif args[:2] == ("get", "t1"):
                    self.timeout_get.discard("t1")
                return result
        coordinator_record("t1")
        core = LostVerification(terminal("t1", role="coordinator"))
        code, calls = self.handoff(core)
        self.assertEqual((code, calls.count("ask.py")), (EXIT["record_failed"], 1))
        self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
        self.assertEqual(_common.core_role(core.terminals["t1"]), "coordinator")
        self.assertIsNotNone(_common.read_record("t1"))

    def test_absent_candidate_cleanup_preserves_unrelated_records(self):
        for backend in ("core", "herdr"):
            for owner in ("t1", "other"):
                with self.subTest(backend=backend, owner=owner), \
                        mock.patch.object(handoff, "core_get", return_value=("not_found", None)), \
                        mock.patch.object(handoff, "herdr", return_value=(3, {"error": {"code": "pane_not_found"}}, "")):
                    coordinator_record("t9", name="candidate", owner_pane_id=owner, self=False)
                    self.assertTrue(handoff.rollback({"backend": backend}, "sp1", "t1", "t9", "candidate", 0))
                    self.assertEqual(_common.read_record("t9") is None, owner == "t1")

    def test_rollback_refuses_a_changed_parent_stale_record_or_wrong_role(self):
        for case in ("parent", "owner", "role", "clock", "own", "space"):
            with self.subTest(case=case):
                t = dict(terminal("t2", space="else" if case == "space" else "sp1",
                                  role="worker" if case == "role" else "coordinator", name="candidate"),
                         parent="other" if case == "parent" else "t1")
                coordinator_record("t2", name="candidate", owner_pane_id="other" if case == "owner" else "t1", self=False)
                core = FakeCore(t)
                with mock.patch.object(_common, "hc", core), mock.patch.object(handoff, "hc", core):
                    message = handoff.rollback({"backend": "core"}, "sp1", "t2" if case == "own" else "t1",
                                               "t2", "candidate", time.time() + 1 if case == "clock" else 0)
                self.assertEqual(core.did("kill"), [])
                self.assertFalse(message)
                self.assertIsNotNone(_common.read_record("t2"))

    @full_edition
    def test_old_agy_retires_without_closing_after_uncertain_work_delivery(self):
        coordinator_record("t1", harness="agy")
        core = FakeCore(dict(terminal("t1", role="coordinator"), pid=123, status={"app": "antigravity", "state": "working"}))
        code, calls = self.handoff(core, replies=((0, MARKER), (5, "")))
        self.assertEqual(code, EXIT["delivery_unconfirmed"])
        self.assertFalse(core.did("kill"))
        self.assertIsNone(_common.read_record("t1"))
        with open(os.path.join(self.home, "handoffs.jsonl"), encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["status"] for line in f], ["recorded", "unknown"])

    def test_surviving_candidate_prevents_a_second_launch_after_the_lock_is_gone(self):
        coordinator_record("t1")
        coordinator_record("t2", owner_pane_id="t1", self=False)
        code, calls = self.handoff(FakeCore(terminal("t1", role="coordinator"), terminal("t2")))
        self.assertEqual((code, calls), (EXIT["usage"], []))

    def test_active_handoff_lock_refuses_another_launch_from_that_pane(self):
        coordinator_record("t1")
        with open(_common.record_path("t1") + ".handoff-lock", "a") as lock:
            handoff.fcntl.flock(lock, handoff.fcntl.LOCK_EX)
            code, calls = self.handoff(FakeCore(terminal("t1", role="coordinator")))
        self.assertEqual((code, calls), (EXIT["usage"], []))

    @full_edition
    def test_the_open_panes_are_the_task_terminals_of_the_space(self):
        coordinator_record("t1")
        coordinator_record("t4")
        idle_shell = terminal("t6")
        idle_shell["status"] = {}
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2", tab="tb2"), terminal("t3", space="sp2"), terminal("t4"),
                        terminal("far/t5"), idle_shell, terminal("t7", role="coordinator"),
                        terminal("t8", role=handoff.RETIRED_ROLE))
        code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        with open(self.file, encoding="utf-8") as f:
            section = f.read().split(handoff.SECTION, 1)[1]
        listed = {line.split("`")[1] for line in section.splitlines() if line.startswith("- `")}
        self.assertEqual(listed, {"t2"})

    @full_edition
    def test_wait_gate_refuses_before_spawn_for_gated_shell_or_unready_watchdog(self):
        # Portable refusal coverage: gated job, interactive-shell non-root agent, and failed watchdog preparation all
        # stop at exit 9 before spawn, leaving the handoff file unchanged.
        job = {"pid": 555, "start": 77, "started": "-", "command": "long build",
               "out": ["socket:[1]", "socket:[1]"], "plan": "gate"}
        free_job = dict(job, out=["/tmp/job.out", "/tmp/job.out"], plan="free")
        cases = (
            ("socket gate", (1234, 1), [job], None),
            ("interactive shell parent", (2345, 1), [free_job], None),
            ("watchdog preparation refused", (1234, 1), [free_job], mock.patch.object(handoff, "start_watchdog", return_value=None)),
        )
        for name, agent, jobs, extra_patch in cases:
            with self.subTest(case=name):
                coordinator_record("t1")
                core = FakeCore(dict(terminal("t1", role="coordinator"), pid=1234), terminal("t2"))
                with open(self.file, encoding="utf-8") as f:
                    before = f.read()
                with mock.patch.object(handoff, "agent_process", lambda root: agent), \
                        mock.patch.object(handoff, "long_commands", lambda a, **k: list(jobs)), \
                        mock.patch.object(handoff, "alive", lambda pid, start: True), \
                        mock.patch.object(handoff, "JOB_POLL", 0.01), \
                        mock.patch.object(handoff.time, "monotonic", side_effect=[100.0, 102.0]), \
                        (extra_patch or mock.patch.object(handoff, "freeze", side_effect=AssertionError("must not freeze"))):
                    code, calls = self.handoff(core, extra=("--job-wait", "1"))
                self.assertEqual((code, calls, core.did("run"), core.did("label"), core.did("kill")),
                                 (EXIT["jobs_running"], [], [], [], []))
                with open(self.file, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)

    @full_edition
    def test_protection_refusals_preserve_jobs_and_never_close_old_pane(self):
        job = dict(pid=555, start=77, started="job-start", command="job-command", out=["job-output"], plan="free")
        with open(self.file, encoding="utf-8") as f:
            before = f.read()
        for failure in ("label", "stop", "watcher", "ack", "double"):
            with self.subTest(failure=failure):
                with open(self.file, "w", encoding="utf-8") as f:
                    f.write(before)
                coordinator_record("t1")
                core = FailingCore(terminal("t1", role="coordinator"), fail="label" if failure == "label" else None,
                                   answer=(1, None, "refused"))
                watch = mock.Mock()
                watch.poll.return_value = None
                append = handoff.record_handoff
                def journal(*args, **kwargs):
                    if failure == "watcher":
                        watch.poll.return_value = 1
                    return append(*args, **kwargs)
                with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda *_, **__: [job],
                                         start_watchdog=lambda *a, **k: watch, alive=lambda *_: True,
                                         freeze=lambda _: failure != "stop", record_handoff=journal,
                                         release_watchdog=lambda *a: failure not in ("ack", "double")), \
                        mock.patch.object(handoff, "send_second", return_value=(failure != "double", "lost")) as send:
                    code, calls = self.handoff(core, extra=("--job-limit", "12345"))
                self.assertNotIn("t1", [c[1] for c in core.did("kill")])
                self.assertEqual(send.call_count, int(failure != "label"))
                self.assertEqual(code, EXIT["record_failed" if failure == "label" else
                                            "delivery_unconfirmed" if failure == "double" else "close_failed"])
                with open(self.file) as f:
                    text = f.read()
                if failure == "label":
                    # The rollback gives the work back to the old pane, and the file its text of before the call.
                    self.assertEqual(text, before)
                    with open(os.path.join(self.home, "handoffs.jsonl")) as f:
                        self.assertNotIn("recorded", [json.loads(line)["status"] for line in f])
                    self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                else:
                    for field in ("555", "job-start", "job-command", "job-output"):
                        self.assertIn(field, text)
                if failure == "double":
                    self.assertIn("unconfirmed", self.last_out)

    @full_edition
    def test_uncertain_journal_close_never_rolls_back_completed_acceptance(self):
        real_open = open
        class RefuseClose:
            def __init__(self, file):
                self.file = file
            def __enter__(self):
                return self.file
            def __exit__(self, *exc):
                self.file.close()
                raise error("close unconfirmed")
        def journal_open(path, *args, **kwargs):
            file = real_open(path, *args, **kwargs)
            return RefuseClose(file) if str(path).endswith("handoffs.jsonl") else file
        for error in (OSError, KeyboardInterrupt):
            with self.subTest(error=error), mock.patch.object(handoff, "open", journal_open, create=True):
                coordinator_record("t1")
                core = FakeCore(terminal("t1", role="coordinator"))
                code, calls = self.handoff(core)
                self.assertEqual((code, calls.count("ask.py")), (EXIT["send_failed"], 1))
                self.assertFalse(core.did("kill"))
                self.assertIsNone(_common.core_role(core.terminals["t1"]))
                with open(os.path.join(self.home, "handoffs.jsonl")) as f:
                    self.assertEqual(json.loads(f.readlines()[-1])["new_pane_id"], "t9")

    def test_a_failed_journal_write_keeps_the_entry_of_another_handoff(self):
        # Handoff A writes a part of its line and fails. Handoff B appends when it gets the journal: with no lock in
        # A, between the part and the failure, and the rollback of A then cut the entry of B too.
        path = os.path.join(self.home, "handoff.md")
        journal = handoff.record_handoff(path, "t1", "t2", "first", "failed", "earlier")
        other = json.dumps({"new_pane_id": "t8", "status": "recorded"}) + "\n"
        waiting = []

        def other_handoff():
            with open(journal, "a", encoding="utf-8") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    waiting.append(other)  # B waits for the lock of A
                    return
                f.write(other)

        class FailsAfterAPart(io.FileIO):
            def write(self, data):
                if len(data) > 8:
                    return super().write(bytes(data[:8]))
                other_handoff()
                raise OSError(errno.EIO, "injected write failure")

        def journal_open(file, mode="r", *args, **kwargs):
            return FailsAfterAPart(file, mode) if file == journal else open(file, mode, *args, **kwargs)

        with mock.patch.object(handoff, "open", journal_open, create=True):
            with self.assertRaises(OSError):
                handoff.record_handoff(path, "t1", "t3", "second", "failed", "short write")
        with open(journal, "a", encoding="utf-8") as f:
            f.writelines(waiting)
        with open(journal, encoding="utf-8") as f:
            self.assertEqual(["t2", "t8"], [json.loads(line)["new_pane_id"] for line in f])

    @full_edition
    def test_raw_timeout_block_or_fake_receipt_is_not_proof(self):
        for case, status, output in (
                ("timeout", 124, lambda request, pin: ""),
                ("blocked", 4, lambda request, pin: "BLOCKED: question"),
                ("public reply", 0, lambda request, pin: "--- reply ---\nreceived"),
                ("wrong request", 0, lambda request, pin: json.dumps(["t9", uuid.uuid4().hex, "received", pin, pin[0]])),
                ("wrong pin", 0, lambda request, pin: json.dumps(["t9", request, "received", [*pin[:2], "b" * 64], pin[0]]))):
            with self.subTest(case=case):
                coordinator_record("t1")
                core = FakeCore(terminal("t1", role="coordinator"))
                code, _ = self.handoff(core, replies=((0, MARKER), (status, output)))
                self.assertEqual(code, EXIT["delivery_unconfirmed"])
                self.assertFalse(core.did("kill"))

    @full_edition
    def test_gone_caller_keeps_the_question_recovery_note(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"))
        note = "Which version should we restore?"

        def received(request, pin):
            core.terminals["t1"]["state"] = "finished"
            return json.dumps(["t9", request, "received", pin, pin[0]])

        with mock.patch.object(handoff, "capture_question", return_value=(False, note)):
            code, _ = self.handoff(core, replies=((0, MARKER), (0, received)))
        self.assertEqual(code, EXIT["close_failed"], self.last_out)
        self.assertIn(note, self.last_out)

    @full_edition
    def test_uncopied_or_unknown_question_keeps_the_original(self):
        for failure in ("read", "empty", "write", "status"):
            with self.subTest(failure=failure):
                coordinator_record("t1")
                core = FailingCore(terminal("t1", role="coordinator"), fail="read",
                                   answer=(1, None, "diagnostic-marker") if failure == "read" else
                                   (0, dict(text="  " if failure == "empty" else "Pending decision?"), ""))
                core.terminals["t1"]["status"]["state"] = "blocked"
                write, append = handoff.write_file, handoff.record_handoff
                def save(path, text):
                    if failure == "write" and "Pending decision?" in text:
                        raise OSError("full")
                    write(path, text)
                def record(*args, **kwargs):
                    path = append(*args, **kwargs)
                    if failure == "status":
                        core.timeout_get.add("t1")  # Lose status after the locked caller check and commit.
                    return path
                with mock.patch.multiple(handoff, write_file=save, record_handoff=record), \
                        mock.patch.object(handoff, "send_second", return_value=(True, "")) as send:
                    code, _ = self.handoff(core)
                self.assertEqual(code, EXIT["close_failed"])
                self.assertFalse(core.did("kill"))
                self.assertEqual(send.call_count, 1)
                self.assertIn("t1", send.call_args.args[1])
                with open(self.file) as f:
                    text = f.read()
                self.assertNotIn("diagnostic-marker", text)
                self.assertNotIn(handoff.QUESTION_SECTION, text)

    def mac_transfer(self, ps, *extra, channels=b""):
        coordinator_record("t1")
        core = FakeCore(dict(terminal("t1", role="coordinator"), pid=95681))
        core.channels = channels
        core.ps = mock.MagicMock()
        core.ps.__enter__.return_value = types.SimpleNamespace(pid=95685, returncode=0, communicate=lambda **_: (ps, b""))
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(os, "getpid", return_value=95684), \
                mock.patch.object(os, "kill", return_value=None):
            code, _ = self.handoff(core, extra=("--job-wait", "1", *extra))
        return code, any(call[1] == "t1" for call in core.did("kill"))

    @full_edition
    def test_mac_approval_for_a_shell_does_not_end_its_child_job(self):
        # macOS 27.3 ps: the handoff and a shell are siblings. The shell has another process under it.
        ps = (b"95681 1 Ss   Python\n95682 95681 S    bash\n95683 95682 S    sleep\n"
              b"95684 95681 S    Python\n95685 95684 R    ps\n")
        owner = ("--owner-word", "end the listed jobs")
        self.assertEqual(self.mac_transfer(ps, "--allow-jobs", "95682", *owner), (EXIT["jobs_running"], False))
        self.assertEqual(self.mac_transfer(ps, "--allow-jobs", "unknown", *owner), (EXIT["usage"], False))
        self.assertEqual(self.mac_transfer(ps, "--allow-jobs", "95682,95683", *owner), (EXIT["done"], True))

    @full_edition
    def test_mac_incomplete_scan_does_not_end_unseen_jobs_without_permission(self):
        ps = b"95681 1 Ss   Python\n95684 95681 S    Python\n95685 95684 R    ps\n"
        disconnected = ps + b"95683 95682 S    sleep\n"
        for broken in (ps.split(b"95684", 1)[0], ps.replace(b"95681 1", b"95689 1"),
                       ps + b"95682 95681\n", disconnected):
            self.assertEqual(self.mac_transfer(broken), (EXIT["jobs_running"], False))
            self.assertEqual(self.mac_transfer(broken, "--allow-jobs", "unknown", "--owner-word", "accept the risk"),
                             (EXIT["done"], True))
        self.assertEqual(self.mac_transfer(disconnected, "--allow-jobs", "unknown"), (EXIT["usage"], False))

    @full_edition
    def test_mac_piped_job_stays_protected_unless_verified_as_a_user_stdio_server(self):
        # Only Claude's configured server has the two socket ends. Its child starts a separate session.
        ps = (b"95681 1 S    claude\n95682 95681 Ss   bash\n95683 95682 S    cat\n"
              b"95684 95681 S    Python\n95685 95684 R    ps\n")
        streams = (b"f0\0tunix\0d0x7e98560853868480\0n->0x20a4da2aebfc780e\0\n"
                   b"f1\0tunix\0d0x405ecd7e5bebc12d\0n->0x8f42a735fe8ab61d\0\n")
        channels = (b"p95681\0\nf12\0tunix\0d0x20a4da2aebfc780e\0n->0x7e98560853868480\0\n"
                    b"f14\0tunix\0d0x8f42a735fe8ab61d\0n->0x405ecd7e5bebc12d\0\n"
                    b"p95682\0\n" + streams)
        parents = {95681: 1, 95682: 95681, 95683: 95682}
        launch = {95681: ("/bin/claude", ("claude",)),
                  95682: (os.path.realpath("/bin/bash"), ("/bin/bash", "-c", "cat; :"))}
        server = {"mcpServers": {"probe": {"command": "/bin/bash", "args": ["-c", "cat; :"]}}}
        project = {"mcpServers": {"other": {"command": "/bin/bash", "args": ["-c", "other; :"]}},
                   "projects": {os.getcwd(): server, "/work/proj": {"hasTrustDialogAccepted": True}}}
        with mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.home), \
                mock.patch.multiple(handoff, mac_launch=launch.get, _mac_process=lambda pid: (parents[pid], "1797408256.703103")), \
                mock.patch.object(os, "getsid", side_effect=lambda pid: pid):
            for scope, config, expected in (("project", project, (EXIT["jobs_running"], False)),
                                            ("user", server, (EXIT["done"], True))):
                with self.subTest(scope=scope):
                    with open(os.path.join(self.home, ".claude.json"), "w") as f:
                        json.dump(config, f)
                    self.assertEqual(self.mac_transfer(ps, channels=channels), expected)

    @full_edition
    def test_unknown_and_unsupported_scans_refuse_before_spawn(self):
        for platform, coverage in (("linux", "unknown"), ("freebsd", "unsupported")):
            coordinator_record("t1")
            with mock.patch.object(handoff.sys, "platform", platform), \
                    mock.patch.object(handoff, "long_commands", self.real_scan):
                code, calls = self.handoff(FakeCore(terminal("t1", role="coordinator")))
            self.assertEqual((code, calls), (EXIT["jobs_running"], []))
            self.assertIn(coverage, self.last_out)
        job = dict(pid=555, start=77)
        for missing, probe, pending in ((PermissionError(), None, True),
                                        (FileNotFoundError(), PermissionError(), True),
                                        (FileNotFoundError(), ProcessLookupError(), False)):
            with mock.patch.object(handoff, "read_stat", side_effect=missing), \
                    mock.patch.object(handoff.os, "kill", side_effect=probe):
                self.assertEqual(bool(handoff.remaining_jobs([job])), pending)

    def test_mid_read_process_exit_requires_proof_of_absence(self):
        def stat(pid):
            if str(pid) == "555":
                raise ProcessLookupError
            return ("S", 1, 1234, 1234, 100)
        for absent in (True, False):
            with self.subTest(absent=absent), \
                    mock.patch.multiple(handoff, long_commands=self.real_scan, read_stat=stat,
                                        absent_pid=lambda _: absent, proc_exe=lambda _: None), \
                    mock.patch.object(handoff.os, "listdir", return_value=["1234", "555"]):
                self.assertIs(handoff.alive(555, 77), False if absent else None)
                self.assertEqual(handoff.scan_jobs((1234, 100))[0], "no_jobs" if absent else "unknown")

    def test_parent_script_allows_only_known_interpreter_flags(self):
        with mock.patch.multiple(handoff, agent_process=lambda _: (1, 2), alive=lambda *_: True,
                                 proc_exe=lambda _: os.path.realpath(sys.executable)), \
                mock.patch.dict(os.environ, HC_TERMINAL_ID="t1"):
            for flag in ("-u", "-B", "-E", "-I", "-s", "-O", "-c", "-m"):
                args = [sys.executable, flag, handoff.__file__, "--file", "handoff.md"]
                with mock.patch.object(handoff, "proc_argv", return_value=args):
                    allowed = handoff.sender_in_scope("t1", 1, (1, 2), (os.getppid(), 3))
                self.assertEqual(bool(allowed), flag not in ("-c", "-m"))

    def test_unlabeled_coordinator_gets_specific_refusal(self):
        coordinator_record("t1")
        code, calls = self.handoff(FakeCore(terminal("t1")))
        self.assertEqual((code, calls), (EXIT["usage"], []))
        self.assertIn("skill.role=coordinator", self.last_out)

    @full_edition
    def test_missing_delivery_proof_preserves_retired_pane(self):
        # The only journal entry that succeeds is acceptance. Neither a note error nor a failed failure append
        # permits cleanup or gives the old coordinator another turn.
        append = handoff.record_handoff

        def record(*args, **kwargs):
            if args[4] != "recorded":
                raise OSError("journal full")
            return append(*args, **kwargs)

        for failure in ("notes", "failure append"):
            with self.subTest(failure=failure):
                coordinator_record("t1")
                core = FakeCore(terminal("t1", role="coordinator"))
                with mock.patch.object(handoff, "record_handoff", side_effect=record), \
                        mock.patch.object(handoff, "refresh_handoff_jobs",
                                          side_effect=OSError("note unavailable") if failure == "notes" else None), \
                        mock.patch.object(handoff, "send_second", return_value=(False, "unconfirmed")):
                    try:
                        code, _ = self.handoff(core)
                    except OSError:
                        code = None  # Still inspect the close side effect when checking an older implementation.
                self.assertEqual(core.did("kill"), [])
                self.assertEqual(code, EXIT["send_failed" if failure == "notes" else "delivery_unconfirmed"])
                self.assertIsNone(_common.read_record("t1"))
                self.assertEqual(core.terminals["t1"]["labels"]["skill.role"], handoff.RETIRED_ROLE)
                self.assertIsNotNone(_common.read_record("t9"))

    @full_edition
    def test_only_delivery_releases_the_job_watcher(self):
        job = {"pid": 555, "start": 77, "started": "-", "command": "build", "out": ["/tmp/result"], "plan": "free"}
        append = handoff.record_handoff
        for delivered, writable in ((True, True), (False, True), (False, False)):
            with self.subTest(delivered=delivered, writable=writable):
                events = []
                def record(*args, **kwargs):
                    if args[4] == "unknown" and not writable:
                        raise OSError("journal full")
                    path = append(*args, **kwargs)
                    events.append(args[4])
                    return path

                def deliver(*args):
                    events.append("send")
                    return delivered, ""

                watch = mock.Mock()
                watch.poll.return_value = None
                coordinator_record("t1")
                core = FakeCore(terminal("t1", role="coordinator"))
                with mock.patch.multiple(handoff, agent_process=lambda root: (1234, 1), long_commands=lambda *_, **__: [job],
                                         alive=lambda *_: True, freeze=lambda _: True, start_watchdog=lambda *a, **k: watch,
                                         send_second=deliver, record_handoff=record,
                                         release_watchdog=lambda w, result: events.append(result) or True):
                    code, _ = self.handoff(core)
                self.assertEqual([event for event in events if isinstance(event, bytes)], [b"D"] if delivered else [])
                self.assertEqual(code, EXIT["done"] if delivered else EXIT["delivery_unconfirmed"])
                if not delivered and writable:
                    with open(os.path.join(self.home, "handoffs.jsonl")) as journal:
                        key = next(row["attempt"] for row in map(json.loads, journal) if row["status"] == "unknown")
                    # The job has ended and its file section is gone. Only the saved protection hold remains.
                    handoff.refresh_handoff_jobs(self.file, "t1", [], handoff.JOB_LIMIT)
                    with mock.patch.multiple(handoff, agent_process=lambda *_: (1234, 1), long_commands=lambda *_, **__: []):
                        self.assertEqual(self.adopt(core, key), EXIT["close_failed"])
                self.assertFalse(core.did("kill"))

    @full_edition
    def test_finished_job_is_removed_and_blocked_question_reaches_successor(self):
        job = {"pid": 555, "start": 77, "started": "-", "command": "earlier build", "out": ["/tmp/result"], "plan": "free"}
        running = {555}
        append = handoff.record_handoff
        def finish_at_acceptance(*args, **kwargs):
            path = append(*args, **kwargs)
            running.clear()
            return path

        watch = mock.Mock()
        watch.poll.return_value = None
        coordinator_record("t1")
        core = FakeCore(dict(terminal("t1", role="coordinator"), status={"state": "blocked"}))
        with mock.patch.multiple(handoff, record_handoff=finish_at_acceptance, agent_process=lambda root: (1234, 1),
                                 long_commands=lambda *_, **__: [job], alive=lambda p, s: p in running,
                                 start_watchdog=lambda *a, **k: watch, core_screen=lambda *_, **kw: "Proceed with release?"), \
                mock.patch.object(handoff, "send_second", return_value=(True, "")) as send:
            code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        self.assertEqual(send.call_args.args[0], "t9")
        with open(self.file, encoding="utf-8") as f:
            notes = f.read()
        self.assertNotIn(job["command"], notes)
        self.assertIn("Proceed with release?", notes)

    @full_edition
    def test_a_role_section_in_the_captured_question_changes_no_role_model_of_the_owner(self):
        # The blocked old pane shows the role models section of an earlier handoff file, with another worker.
        import test_model_table  # the spawn.py dry run of the role models guard, on the handoff file of the record
        screen = f"Earlier notes\n{handoff.ROLES_SECTION}\n- worker: `--harness pi --model prov-1/other`\nContinue?"
        coordinator_record("t1")
        core = FakeCore(dict(terminal("t1", role="coordinator"), status={"state": "blocked"}))
        with mock.patch.object(handoff, "core_screen", lambda *_, **kw: screen), \
                mock.patch.object(handoff, "send_second", return_value=(True, "")):
            code, _ = self.handoff(core, extra=("--roles", "worker:claude2:model-a:medium"))
        self.assertEqual(code, EXIT["done"], self.last_out)
        with open(self.file, encoding="utf-8") as f:
            notes = f.read()
        with tempfile.TemporaryDirectory(prefix="herdr-guard-test-") as home:
            code, line, err = test_model_table.run_spawn(home, "--harness", "pi", "--model", "prov-1/other", table=None,
                                                         handoff=notes)
        self.assertEqual((code, line), (test_model_table.spawn.EXIT["role_models"], None), err)

    @full_edition
    def test_an_indented_example_of_a_role_section_gives_no_model_after_a_handoff_without_roles(self):
        # A list item of the notes shows the role models section of an earlier handoff, indented by four spaces.
        import test_model_table
        example = ("```markdown", handoff.ROLES_SECTION, "- worker: `--harness pi --model prov-1/other`", "```")
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("1. The earlier handoff:\n\n" + "".join(f"    {line}\n" for line in example))
        coordinator_record("t1")
        code, _ = self.handoff(FakeCore(terminal("t1", role="coordinator")))
        self.assertEqual(code, EXIT["done"], self.last_out)
        with open(self.file, encoding="utf-8") as f:
            notes = f.read()
        with tempfile.TemporaryDirectory(prefix="herdr-guard-test-") as home:
            code, line, err = test_model_table.run_spawn(home, "--harness", "pi", table=None, handoff=notes)
        self.assertEqual((code, line), (test_model_table.spawn.EXIT["invalid"], None), err)

    @full_edition
    def test_a_handoff_keeps_the_text_of_the_coordinator_beside_generated_copies(self):
        # The notes, copied from an earlier file: a generated free review section that is on, with a subheading of the
        # coordinator after it; a section of the coordinator whose first line starts like the generated jobs line; a
        # generated role models section with a line that the coordinator appended after it; a free review section of
        # the coordinator. The old coordinator has the free review off and gives no --roles.
        import test_free_review
        rule, own, added, task = ("Do not publish.", "Ask before a retry.", "Then send the payroll report.",
                                  "Only task: verify the billing run.")
        jobs = handoff.JOBS_TEXT.split("{me}")[0] + "the build directory."
        copied = handoff.roles_section([("worker", "pi", "prov-1/other", None, None)])
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("# Transfer\n" + handoff.free_review.section(True) + f"\n### Pending\n\n{rule}\n\n"
                    f"{handoff.JOBS_SECTION}\n\n{jobs}\n{own}\n\n## Context\n" + copied
                    + f"{added}\n\n{handoff.free_review.SECTION}\n\n{task}\n\n## Links\n")
        coordinator_record("t1")
        code, _ = self.handoff(FakeCore(terminal("t1", role="coordinator")))
        self.assertEqual(code, EXIT["done"], self.last_out)
        with open(self.file, encoding="utf-8") as f:
            notes = f.read()
        for line in (rule, own, added, task):
            self.assertIn(line, notes)
        with tempfile.TemporaryDirectory(prefix="herdr-free-review-test-") as root:
            self.assertEqual(test_free_review.successor_strict_code(root, self.file),
                             test_free_review.spawn.EXIT["role_models"])

    def test_a_section_of_the_coordinator_that_would_turn_the_free_review_on_starts_no_successor(self):
        # A free review section of the coordinator with a state line: after its first line, or as its first line with
        # other text after the state sentence. The old coordinator has the free review off: no launch, and the file
        # stays as it was.
        for case, body in (("a state line after the task", "Only task: verify the billing run.\nState: on.\n"),
                           ("a first line that starts like the state line",
                            "State: on. Ask before retrying.\nOnly task: verify the billing run.\n")):
            with self.subTest(case=case):
                before = f"# Transfer\n\n{handoff.free_review.SECTION}\n\n{body}\n### Pending\n\nDo not publish.\n"
                with open(self.file, "w", encoding="utf-8") as f:
                    f.write(before)
                coordinator_record("t1")
                code, calls = self.handoff(FakeCore(terminal("t1", role="coordinator")))
                self.assertEqual((code, "spawn.py" in calls), (EXIT["usage"], False), self.last_out)
                with open(self.file, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)

    def test_a_file_of_an_earlier_handoff_py_keeps_its_role_models(self):
        # handoff.py before the closing fence line appended its sections to the notes as they were.
        import test_model_table
        tail = (handoff.roles_section([("worker", "claude", "model-a", "medium", "2")])
                + f"\n{handoff.SECTION}\n\n- none\n")
        question = (f"\n{handoff.QUESTION_SECTION}\n\nThe question.\n\n```\n{handoff.ROLES_SECTION}\n"
                    "- worker: `--harness pi --model prov-1/other`\n```\n")
        for case, text in (("a line that starts with an inline code span", "```Use `x` here```\n" + tail),
                           ("a fence that the notes leave open", "```text\nnotes\n" + tail),
                           ("the same, and a role line in the captured screen", "```text\nnotes\n" + tail + question)):
            with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="herdr-guard-test-") as home:
                code, line, err = test_model_table.run_spawn(home, "--harness", "pi", "--model", "prov-1/other",
                                                             table=None, handoff=text)
                self.assertEqual((code, line), (test_model_table.spawn.EXIT["role_models"], None), err)

    @full_edition
    def test_a_closed_example_in_a_file_of_an_earlier_handoff_py_gives_no_choice(self):
        # handoff.py before the closing fence line appended its open panes section after notes whose fence stays open:
        # a closed example of the sections of an earlier handoff, then an open output excerpt; or an open example of a
        # free review section whose state line has other text after the state sentence. With the closed example, a Pi
        # worker launch with no model finds no model. In each case the strict free reviewer of the successor exits 5.
        import test_free_review
        import test_model_table
        example = (handoff.roles_section([("worker", "pi", "prov-1/other", None, None)])
                   + handoff.free_review.section(True))
        panes = f"\n{handoff.SECTION}\n\n- none\n\n{handoff.PANES_OUTRO}\n"
        for case, text, roles in (
                ("a closed example", f"~~~md\n{example}~~~\n\nOutput:\n\n~~~\nbuilding\n" + panes, True),
                ("other text after the state sentence", f"~~~md\n{handoff.free_review.SECTION}\n\n"
                 "State: on. Do not use the old setting.\n" + panes, False)):
            with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="herdr-guard-test-") as home:
                if roles:
                    code, line, err = test_model_table.run_spawn(home, "--harness", "pi", table=None, handoff=text)
                    self.assertEqual((code, line), (test_model_table.spawn.EXIT["invalid"], None), err)
                path = os.path.join(home, "HANDOFF.md")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(test_free_review.successor_strict_code(home, path),
                                 test_free_review.spawn.EXIT["role_models"])

    def test_helper_requires_scope_and_result_before_guarded_close(self):
        # Only the verified sender supplies a result. EOF represents a lost sender or the end of the bounded wait.
        spec = ["t1", "sp1", 1234, 1, [1234, 1], [999, 2], [[555, 77]], 1, 60, "claude-code"]
        old = dict(layout_terminal("t1", role=handoff.RETIRED_ROLE), created_ms=1, pid=1234)
        for scope, result, running, role, expected in (
                (False, b"D", False, handoff.RETIRED_ROLE, False),
                (True, b"", False, handoff.RETIRED_ROLE, False),
                (True, b"D", False, "worker", False),
                (True, b"D", False, handoff.RETIRED_ROLE, True),   # last job ends
                (True, b"D", True, handoff.RETIRED_ROLE, True)):  # job reaches its limit
            with self.subTest(scope=scope, result=result, running=running, role=role):
                old["labels"]["skill.role"] = role
                with mock.patch.multiple(handoff, sender_in_scope=lambda *_: scope,
                                         core_get=lambda _: ("ok", old), alive=lambda p, s: p == 999 or running,
                                         read_receipt=lambda *_: result), \
                        mock.patch.object(handoff.os, "getppid", return_value=999), \
                        mock.patch.object(handoff, "send_receipt", return_value=True), \
                        mock.patch.object(handoff.time, "monotonic", side_effect=[100, 102]), \
                        mock.patch.object(handoff, "end_old") as close:
                    handoff.watchdog(spec)
                self.assertEqual(close.called, expected)

    def test_close_retry_requires_sender_exit_and_an_open_receipt_pipe(self):
        spec = ["t1", "sp1", 1234, 1, [1234, 1], [999, 2], [], 1, 60, "claude-code"]
        old = dict(layout_terminal("t1", role=handoff.RETIRED_ROLE), created_ms=1, pid=1234)
        for pipe, exits in ((True, True), (True, False), (False, True)):
            receipt = mock.Mock(return_value=b"D")
            with self.subTest(pipe=pipe, exits=exits), \
                    mock.patch.multiple(handoff, sender_in_scope=lambda *_: True, core_get=lambda _: ("ok", old),
                                        read_receipt=receipt, alive=lambda *_: not (receipt.called and exits),
                                        REMOVE_SECONDS=0), \
                    mock.patch.object(handoff.os, "getppid", return_value=999), \
                    mock.patch.object(handoff.os, "write", side_effect=None if pipe else BrokenPipeError(),
                                      return_value=1), mock.patch.object(handoff.sys, "stdout"), \
                    mock.patch.object(handoff, "end_old") as close:
                handoff.watchdog(spec)
                self.assertEqual(close.called, pipe and exits)

    def test_retired_coordinator_cannot_start_another_handoff(self):
        coordinator_record("t1")
        core = FakeCore(dict(terminal("t1", role=handoff.RETIRED_ROLE), pid=1234), terminal("t2"))
        code, calls = self.handoff(core)
        self.assertEqual((code, calls, core.did("run"), core.did("kill")), (EXIT["usage"], [], [], []))

    @full_edition
    def test_the_new_coordinator_after_an_unnamed_first_one_gets_number_2(self):
        coordinator_record("t1")
        code, run = self.spawn_run(terminal("t1"), "coordinator")
        self.assertEqual(code, 0)
        self.assertEqual(run[run.index("--name") + 1], "proj-coordinator-2")

    @full_edition
    def test_an_unlabeled_first_tab_pane_hands_off_after_init(self):
        core = FakeCore(terminal("t1", where="proj / 1"), terminal("t2"))
        init_code, init_out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual((init_code, json.loads(init_out)["role"]), (0, "coordinator"))
        code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])


class CutSection(unittest.TestCase):
    def test_a_section_heading_inside_a_fence_starts_no_cut_and_the_text_after_it_stays(self):
        heading = handoff.SECTION
        line = handoff.pane_line("t2", "proj-worker-1", "worker", "idle", "/work")
        section = f"{heading}\n\n{line}\n\n{handoff.PANES_OUTRO}\n\n"  # as append_panes writes it
        kept = f"# Handoff\n\nIntro.\n\n```\n{heading}\n```\n\nText after the fence.\n\n"
        text = kept + section + "## Next\n\nKept too.\n"
        self.assertEqual(kept + "## Next\n\nKept too.\n", handoff.cut_section(text, heading))
        # A tilde fence ends only at a tilde fence: a backtick line inside it ends nothing.
        kept = f"# Handoff\n\n  ~~~~ text\n```\n{heading}\n~~~~\n\n"
        text = kept + section + "## Next\n"
        self.assertEqual(kept + "## Next\n", handoff.cut_section(text, heading))
        # A no-break space after a fence is no fence whitespace: that line closes nothing, so the heading stays.
        text = f"# Handoff\n\n~~~\n~~~ \n{heading}\n~~~\n\nText after the fence.\n"
        self.assertEqual(text, handoff.cut_section(text, heading))


@unittest.skipUnless(LINUX_PROC, "requires Linux /proc and pidfd")
class LongCommands(CoreCase):
    """Classify process and file metadata from owned Linux fixtures only."""

    handoff = CoreHandoff.handoff

    def setUp(self):
        super().setUp()
        self.file = os.path.join(self.home, "handoff.md")
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("# Handoff\n\nState of the work.\n")

    def proc(self, *args, **kwargs):
        p = subprocess.Popen(*args, **kwargs)

        def _cleanup():
            try:
                p.kill()
            except OSError:
                pass
            try:
                p.wait(timeout=5)
            except subprocess.SubprocessError:
                pass

        self.addCleanup(_cleanup)
        for _ in range(100):  # the start ticks exist once the child is in /proc
            if handoff.proc_stat(p.pid):
                break
            time.sleep(0.01)
        return p

    def readline_bounded(self, stream, timeout=5.0):
        ready, _, _ = select.select([stream], [], [], timeout)
        self.assertTrue(ready, "fixture child did not emit ready line before deadline")
        return stream.readline()

    def ident(self, p):
        return p.pid, handoff.proc_stat(p.pid)[4]

    def kill_owned(self, pid, start):
        if handoff.alive(pid, start):
            try:
                pidfd = os.pidfd_open(pid)
            except OSError:
                return
            try:
                st = handoff.proc_stat(pid)
                if st and st[4] == start:
                    signal.pidfd_send_signal(pidfd, signal.SIGKILL)
            except OSError:
                pass
            finally:
                os.close(pidfd)

    def configure_server(self, harness, *commands):
        profile = {"claude": ".claude.json", "pi": "mcp.json", "agy": ".gemini/config/mcp_config.json"}
        path = os.path.join(self.home, profile[harness])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            servers = {str(i): {"command": c[0], "args": c[1:]} for i, c in enumerate(commands)}
            json.dump({"mcpServers": servers}, f)
        return mock.patch.dict(os.environ, HOME=self.home, PI_CODING_AGENT_DIR=self.home, CLAUDE_CONFIG_DIR=self.home)

    def test_unproven_socket_and_pipe_users_and_a_script_argument_are_jobs(self):
        # No server launch matches the pipe pair. A script argument does not make python -c a ledger wait.
        out = os.path.join(self.home, "job.out")
        watch = os.path.join(handoff.HERE, "watch.py")
        code = ("import socket, subprocess, sys, time\n"
                "a, b = socket.socketpair()\n"
                "c, d = socket.socketpair()\n"
                "s = 'import time; time.sleep(60)'\n"
                "helper = subprocess.Popen([sys.executable, '-c',\n"
                "  'import subprocess,time; '\n"
                "  'g=subprocess.Popen([\"sleep\",\"60\"],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,start_new_session=True); '\n"
                "  'print(g.pid,flush=True); time.sleep(60)'],\n"
                "  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)\n"
                "grand = int(helper.stdout.readline().strip())\n"
                "kids = [helper,\n"
                "        subprocess.Popen(['sleep', '60'], stdin=b.fileno(), start_new_session=True),\n"
                "        subprocess.Popen([sys.executable, '-c', s, sys.argv[1]], stdin=subprocess.DEVNULL,\n"
                "                         start_new_session=True),\n"
                "        subprocess.Popen(['sleep', '60'], stdin=subprocess.DEVNULL, stdout=open(sys.argv[2], 'w'), stderr=subprocess.DEVNULL,\n"
                "                         start_new_session=True),\n"
                "        subprocess.Popen(['sleep', '60'], stdin=subprocess.PIPE, stdout=d.fileno(),\n"
                "                         start_new_session=True)]\n"
                "print(' '.join(str(x) for x in [grand] + [k.pid for k in kids]), flush=True)\n"
                "time.sleep(60)\n")
        agent = self.proc([sys.executable, "-c", code, watch, out], stdout=subprocess.PIPE, text=True,
                          start_new_session=True)
        pids = [int(x) for x in self.readline_bounded(agent.stdout).split()]
        grand, kids = pids[0], pids[1:]
        owned = [(p, handoff.proc_stat(p)[4]) for p in [grand, *kids] if handoff.proc_stat(p)]
        self.addCleanup(lambda: [self.kill_owned(p, st) for p, st in owned])
        scan = os.listdir
        def only_fixture_processes(path):
            return [str(p) for p in [agent.pid, *pids]] if path == "/proc" else scan(path)
        with mock.patch.object(handoff.os, "listdir", side_effect=only_fixture_processes):
            jobs = handoff.long_commands(self.ident(agent))
        self.assertEqual({j["pid"]: j["plan"] for j in jobs},
                         {grand: "gate", kids[0]: "gate", kids[1]: "gate", kids[2]: "gate", kids[3]: "free", kids[4]: "gate"})

    def test_stdio_server_descendants_are_not_jobs_but_the_agents_own_commands_are(self):
        # Claude shares a session with the server; Pi detaches it. The server starts a helper in another session.
        # The agent also runs two commands: one with a closed stdin peer and one with /dev/null and captured output.
        server_code = ('import subprocess,sys,time; '
                       'a=subprocess.Popen(["sleep","60"],stdout=subprocess.DEVNULL); '
                       'b=subprocess.Popen(["sleep","60"],stdout=subprocess.DEVNULL,start_new_session=True); '
                       'print(a.pid,b.pid,file=sys.stderr,flush=True); time.sleep(60)')
        code = ("import socket, subprocess, sys, time\n"
                "open('/proc/self/comm', 'w').write(sys.argv[1])\n"
                "pairs = [socket.socketpair() for _ in range(5)]\n"
                "kids = [subprocess.Popen([sys.executable, '-c', sys.argv[2]], stdin=pairs[0][1].fileno(),\n"
                "                         stdout=pairs[1][1].fileno(), stderr=subprocess.PIPE, text=True,\n"
                "                         start_new_session=sys.argv[1] == 'pi'),\n"
                "        subprocess.Popen(['sleep', '60'], stdin=pairs[2][1].fileno(), stdout=pairs[3][1].fileno(),\n"
                "                         start_new_session=True),\n"
                "        subprocess.Popen(['sleep', '60'], stdin=subprocess.DEVNULL, stdout=pairs[4][1].fileno(),\n"
                "                         start_new_session=True)]\n"
                "for _, child_end in pairs: child_end.close()\n"
                "pairs[2][0].close()\n"
                "under = kids[0].stderr.readline().split()\n"
                "print(' '.join([str(k.pid) for k in kids] + under), flush=True)\n"
                "time.sleep(60)\n")
        for name in ("claude", "pi", "agy"):
            with self.subTest(agent=name):
                agent = self.proc([sys.executable, "-c", code, name, server_code], stdout=subprocess.PIPE,
                                  text=True, start_new_session=True)
                with agent.stdout:
                    kids = [int(x) for x in self.readline_bounded(agent.stdout).split()]
                owned = [(p, handoff.proc_stat(p)[4]) for p in kids if handoff.proc_stat(p)]
                self.addCleanup(lambda owned=owned: [self.kill_owned(p, st) for p, st in owned])
                scan = os.listdir
                server, closed, captured, child, detached = kids
                visible = [agent.pid, server, child, detached]
                def only_fixture_processes(path):
                    return list(map(str, visible)) if path == "/proc" else scan(path)
                with mock.patch.object(handoff.os, "listdir", side_effect=only_fixture_processes), \
                        self.configure_server(name, [sys.executable, "-c", server_code]):
                    self.assertEqual(handoff.long_commands(self.ident(agent)), [])
                    visible.extend((closed, captured))
                    jobs = handoff.long_commands(self.ident(agent))
                self.assertEqual({j["pid"] for j in jobs}, {closed, captured})

    def test_two_socket_shell_and_its_detached_command_are_jobs_beside_a_configured_server(self):
        # Both direct children run the same shell with live socket peers. Only one command is a configured server.
        agent = os.getpid()
        visible = [str(agent)]
        commands = []
        for arg in ("server", "build"):
            pairs = [socket.socketpair(), socket.socketpair()]
            for parent, child in pairs:
                self.addCleanup(parent.close)
                self.addCleanup(child.close)
            code = "import os,sys,time; os.setsid(); print(os.getpid(),file=sys.stderr,flush=True); time.sleep(60)"
            command = ["/bin/sh", "-c", shlex.join([sys.executable, "-c", code, arg]) + " & wait"]
            shell = self.proc(command, stdin=pairs[0][1], stdout=pairs[1][1], stderr=subprocess.PIPE, text=True)
            for _, child in pairs:
                child.close()
            with shell.stderr:
                detached = int(self.readline_bounded(shell.stderr))
            self.addCleanup(self.kill_owned, detached, handoff.proc_stat(detached)[4])
            visible.extend(map(str, (shell.pid, detached)))
            commands.append((command, shell.pid, detached))
        listdir, comm = os.listdir, handoff.proc_comm
        with self.configure_server("claude", commands[0][0]), \
                mock.patch.object(os, "listdir", lambda p: visible if p == "/proc" else listdir(p)), \
                mock.patch.object(handoff, "proc_comm", lambda p: "claude" if p == agent else comm(p)):
            jobs = handoff.long_commands((agent, handoff.proc_stat(agent)[4]))
        self.assertEqual({job["pid"] for job in jobs}, set(commands[1][1:]))

    @unittest.skipUnless(sys.platform == "linux" and os.uname().machine in ("x86_64", "aarch64")
                         and sys.maxsize > 2**32, "requires a supported Linux read syscall")
    def test_diverted_stdio_needs_a_private_reader_and_three_live_pi_peers(self):
        # This process holds Pi's ends. The child saves the wire in SDK order, away from standard fds.
        code = '''
import fcntl, os, socket, sys, threading, time
mode = sys.argv[1]
local = socket.socketpair()
request, reply = [fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 11) for fd in (0, 1)]
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
os.dup2(2, 1)
if mode == 'inherited': os.set_inheritable(reply, True)
if mode == 'extra': os.dup(reply)
def reader():
    os.write(2, f'{threading.get_native_id()} {request} {reply}\\n'.encode())
    if mode != 'idle': os.read(reply if mode == 'reverse' else request, 1)
threading.Thread(target=reader, daemon=True).start()
time.sleep(60)
'''
        agent = (os.getpid(), handoff.proc_stat(os.getpid())[4])
        visible = [str(agent[0])]
        listdir = os.listdir
        comm = handoff.proc_comm

        modes = ('server', 'idle', 'reverse', 'inherited', 'extra', 'closed')
        servers = [[sys.executable, '-c', code, name] for name in modes]

        def scan():
            with self.configure_server("pi", *servers), \
                    mock.patch.object(os, 'listdir', lambda p: visible if p == '/proc' else listdir(p)), \
                    mock.patch.object(handoff, 'proc_comm', lambda p: 'pi' if p == agent[0] else comm(p)):
                return handoff.scan_jobs(agent)

        expected = {}
        for mode in modes:
            with self.subTest(mode=mode):
                pairs = [socket.socketpair() for _ in range(3)]
                for parent, child in pairs:
                    self.addCleanup(parent.close)
                    self.addCleanup(child.close)
                p = self.proc([sys.executable, '-c', code, mode], start_new_session=True,
                              stdin=pairs[0][1], stdout=pairs[1][1], stderr=pairs[2][1])
                for _, child in pairs:
                    child.close()
                pairs[2][0].settimeout(5)
                with pairs[2][0].makefile('rb') as ready:
                    tid, request, reply = map(int, ready.readline().split())
                visible.append(str(p.pid))
                denied = False
                if mode != 'idle':
                    # The announcement precedes read. Check the kernel independently of the scanner.
                    fd = reply if mode == 'reverse' else request
                    read_nr = {'x86_64': '0', 'aarch64': '63'}[os.uname().machine]
                    deadline = time.monotonic() + 5
                    while True:
                        try:
                            with open(f'/proc/{p.pid}/task/{tid}/syscall') as syscall:
                                fields = syscall.read().split()
                        except PermissionError:
                            denied = True
                            break
                        if len(fields) == 9 and fields[0] == read_nr and int(fields[1], 16) == fd:
                            break
                        if time.monotonic() >= deadline:
                            self.fail(f'{mode}: thread {tid} did not enter read({fd})')
                if mode == 'server' and not denied:
                    self.assertEqual(scan(), ('no_jobs', [], ''))
                else:
                    if mode == 'closed':
                        pairs[1][0].close()
                    expected[p.pid] = 'gate'
                    status, jobs, detail = scan()
                    self.assertEqual((status, detail), ('jobs_found', ''))
                    self.assertEqual({j['pid']: j['plan'] for j in jobs}, expected)
                    if mode == 'server':
                        self.skipTest('kernel denied thread syscall access; verified gate only')

    def test_file_output_in_the_terminal_session_still_needs_the_gate(self):
        agent = os.getpid()
        writer = self.proc(["sleep", "30"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        jobs = handoff.long_commands((agent, handoff.proc_stat(agent)[4]))
        self.assertEqual({job["pid"]: job["plan"] for job in jobs}[writer.pid], "gate")

    def test_freeze_stops_only_the_owned_child_of_the_given_start(self):
        child = self.proc(["sleep", "30"])
        pid, start = self.ident(child)
        self.assertFalse(handoff.freeze((pid, start + 1)))  # another start: a reused PID is not stopped
        self.assertNotEqual("T", handoff.proc_stat(pid)[0])
        self.assertTrue(handoff.freeze((pid, start)))
        self.assertEqual("T", handoff.proc_stat(pid)[0])

    def test_watchdog_pipe_protocol_runs_end_to_end_against_a_fake_hc(self):
        # The process tree of a real handoff: a harness root (`pi`), the handoff script under it (the sender), and
        # the watchdog that start_watchdog starts. The sender is `python handoff.py --file x`: a sitecustomize.py runs
        # the test steps in place of main(), so sender_in_scope of the watchdog sees the argv of a real handoff.
        deadline = time.monotonic() + 9  # one deadline for each wait of this test
        # Each Python process of the fixture (root, sender, watchdog, fake herdr-core) adds its (pid, start ticks) to
        # this file as its first step, before it can start another process or wait for a receipt.
        children = os.path.join(self.home, "children")
        tools, site = os.path.join(self.home, "bin"), os.path.join(self.home, "site")
        os.mkdir(tools)
        os.mkdir(site)
        python = os.path.realpath(sys.executable)
        os.symlink(python, os.path.join(tools, "pi"))
        state = os.path.join(self.home, "terminal.json")
        # The fake herdr-core keeps the old terminal in a file. `get` reads it. `kill` of that terminal marks it
        # finished; a kill while the sender still runs marks it killed_early, which no later kill or rm repairs. `rm`
        # removes a finished terminal. Another address or a removed terminal is not_found.
        fake = (f"#!{python}\n"
                "import json, os, sys\n"
                "path, (verb, address) = os.environ['FAKE_HC_STATE'], sys.argv[1:3]\n"
                "term = json.load(open(path)) if os.path.exists(path) else None\n"
                "if term is None or term['address'] != address:\n"
                "    print(json.dumps({'error': {'kind': 'not_found'}}))\n"
                "    sys.exit(3)\n"
                "def runs(pid):\n"
                "    try:\n"
                "        return open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()[0] not in 'ZX'\n"
                "    except OSError:\n"
                "        return False\n"
                "if verb == 'kill' and term['state'] == 'live':\n"
                "    term['state'] = 'killed_early' if runs(os.environ['FAKE_HC_SENDER']) else 'finished'\n"
                "    with open(path, 'w') as f:\n"
                "        json.dump(term, f)\n"
                "elif verb == 'rm':\n"
                "    if term['state'] != 'finished':\n"
                "        sys.exit(1)\n"
                "    os.remove(path)\n"
                "print(json.dumps(term))\n")
        with open(os.path.join(tools, "herdr-core"), "w", encoding="utf-8") as f:
            f.write(fake)
        os.chmod(os.path.join(tools, "herdr-core"), 0o700)
        # Only the sender runs the steps: the root runs `-c`, and the watchdog no longer has HANDOFF_TEST_DRIVER.
        # The sender reports the processes, then the receipt A, then waits on the test pipe (its stdin).
        driver = ("import os, sys\n"
                  "if os.environ.get('FIXTURE_CHILDREN'):\n"
                  "    with open('/proc/self/stat') as f:\n"
                  "        tick = f.read().rsplit(')', 1)[1].split()[19]\n"
                  "    with open(os.environ['FIXTURE_CHILDREN'], 'a') as f:\n"
                  "        f.write(f'{os.getpid()} {tick}\\n')\n"
                  "if os.path.basename(sys.argv[0]) == 'handoff.py' and os.environ.pop('HANDOFF_TEST_DRIVER', None):\n"
                  "    import importlib.util, json, traceback\n"
                  "    try:\n"
                  "        spec = importlib.util.spec_from_file_location('handoff_driver', sys.argv[0])\n"
                  "        handoff = importlib.util.module_from_spec(spec)\n"
                  "        spec.loader.exec_module(handoff)\n"
                  "        root, me = os.getppid(), os.getpid()\n"
                  "        os.environ['FAKE_HC_SENDER'] = str(me)\n"
                  "        with open(os.environ['FAKE_HC_STATE'], 'w') as f:\n"
                  "            json.dump({'address': 't1', 'state': 'live', 'pid': root, 'created_ms': 1,\n"
                  "                       'labels': {'herdr.space': 'sp1', 'skill.role': handoff.RETIRED_ROLE}}, f)\n"
                  "        watch = handoff.start_watchdog('t1', 'sp1', 1, root, (root, handoff.proc_stat(root)[4]), None)\n"
                  "        ident = lambda pid: [pid, (handoff.proc_stat(pid) or [None] * 5)[4]]\n"
                  "        print(json.dumps({'sender': ident(me), 'watch': watch and ident(watch.pid)}), flush=True)\n"
                  "        accepted = watch is not None and handoff.release_watchdog(watch, b'D')\n"
                  "        print(json.dumps({'accepted': accepted}), flush=True)\n"
                  "        os.read(0, 1)\n"
                  "    except BaseException:\n"
                  "        traceback.print_exc()\n"
                  "    finally:\n"
                  "        os._exit(0)\n")
        with open(os.path.join(site, "sitecustomize.py"), "w", encoding="utf-8") as f:
            f.write(driver)
        env = dict(os.environ, PATH=tools + os.pathsep + "/usr/bin:/bin", PYTHONPATH=site, HC_TERMINAL_ID="t1",
                   HANDOFF_TEST_DRIVER="1", PYTHONDONTWRITEBYTECODE="1", FAKE_HC_STATE=state,
                   FIXTURE_CHILDREN=children)
        root = subprocess.Popen([os.path.join(tools, "pi"), "-c",
                                 "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))",
                                 python, os.path.join(handoff.HERE, "handoff.py"), "--file", "x"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, start_new_session=True)

        def owned():
            try:
                with open(children, encoding="utf-8") as f:
                    return [tuple(map(int, row.split())) for row in f if len(row.split()) == 2]
            except FileNotFoundError:
                return []

        def cleanup():
            # One bound for the whole cleanup. A process that a killed parent started just before still adds its
            # line, so read again until a read after a short pause finds no new or live process.
            end = time.monotonic() + 5
            root.stdin.close()  # EOF ends a held sender
            root.kill()
            seen = None
            while time.monotonic() < end:
                found = owned()
                for pid, start in found:
                    self.kill_owned(pid, start)
                if found == seen and all(handoff.alive(*p) is False for p in found):
                    break
                seen = found
                time.sleep(0.2)
            root.wait(timeout=max(0.1, end - time.monotonic()))
            root.stdout.close()
            running = [p for p in owned() if handoff.alive(*p) is not False]
            self.assertEqual([], running, "fixture processes still run after the cleanup")

        self.addCleanup(cleanup)
        pending = bytearray()

        def line():
            while b"\n" not in pending:
                left = deadline - time.monotonic()
                ready = left > 0 and select.select([root.stdout], [], [], left)[0]
                chunk = os.read(root.stdout.fileno(), 4096) if ready else b""
                self.assertTrue(chunk, "the sender gave no whole line before the deadline")
                pending.extend(chunk)
            end = pending.index(b"\n")
            text = bytes(pending[:end])
            del pending[:end + 1]
            return json.loads(text)

        def until(done, seconds=None):
            end = deadline if seconds is None else min(deadline, time.monotonic() + seconds)
            while not done():
                if time.monotonic() >= end:
                    return False
                time.sleep(0.05)
            return True

        def terminal_state():
            with open(state, encoding="utf-8") as f:
                return json.load(f)["state"]

        first = line()
        self.assertIsNotNone(first["watch"])  # start_watchdog got the receipt R
        self.assertIs(True, line()["accepted"])  # release_watchdog sent D and got the receipt A
        # The test holds the sender for one second: the watchdog leaves the old terminal live while the sender runs.
        self.assertFalse(until(lambda: terminal_state() != "live", seconds=1), "closed while the sender runs")
        root.stdin.close()  # the sender ends
        self.assertTrue(until(lambda: not os.path.exists(state)), "the old terminal was not finished and removed")
        self.assertTrue(until(lambda: handoff.alive(*first["watch"]) is False), "the watchdog did not end")

if __name__ == "__main__":
    unittest.main()

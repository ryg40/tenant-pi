"""Coordinator transfer, rollback and retirement on herdr-core.

The fake `hc` of test_core_layout.py keeps the terminals. A fake `subprocess` stands for spawn.py and ask.py.
No herdr-core is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import select
import signal
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_core_layout import CoreCase, FakeCore as LayoutCore, init, load, terminal  # noqa: E402

import _common  # noqa: E402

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

    def Popen(self, cmd, **kwargs):
        # The intermediate process that starts the helper and exits.
        self.helpers.append(types.SimpleNamespace(address=cmd[-1], space=cmd[-2],
                                                  after_kill=bool(self.core.did("kill"))))
        self.calls.append("helper")
        return types.SimpleNamespace(wait=lambda timeout=None: 0)

    def run(self, cmd, **kwargs):
        script = os.path.basename(cmd[1])
        self.calls.append(script)
        if script == "spawn.py":
            self.spawns.append(cmd)
            self.core.terminals["t9"] = dict(terminal("t9", role="coordinator", name="proj-coordinator-2"), parent="t1")
            coordinator_record("t9", name="proj-coordinator-2", owner_pane_id="t1", self=False)
            out = json.dumps({"pane_id": "t9", "name": "proj-coordinator-2"})
            return types.SimpleNamespace(returncode=0, stdout=out + "\n", stderr="")
        code, reply = self.replies.pop(0)
        # Exit 4 prints its result line and no reply, as ask.py does.
        out = f"pane=t9\n{reply}\n" if code == 4 else f"pane=t9\n--- reply ---\n{reply}\n"
        return types.SimpleNamespace(returncode=code, stdout=out, stderr="")


def coordinator_record(address, space="sp1", **extra):
    _common.write_record(address, dict({"pane_id": address, "role": "coordinator", "harness": "claude",
                                        "workspace_id": space, "session": "primary", "self": True,
                                        "backend": "herdr-core", "created_at_epoch": time.time()}, **extra))


class FakeCore(LayoutCore):
    def __call__(self, *args, timeout=None):
        result = super().__call__(*args, timeout=timeout)
        if args[:2] == ("kill", "t9"):
            self.terminals["t9"]["state"] = "finished"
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
        with mock.patch.object(handoff, "subprocess", scripts):
            code, out = self.run_main(handoff, core, core.terminals["t1"],
                                      ["handoff.py", "--file", self.file, "--timeout", "5", *extra])
        self.helpers, self.spawns, self.last_out = scripts.helpers, scripts.spawns, out
        return code, scripts.calls

    def removed(self, core, address, space="sp1", created_ms=None, pid=None):
        """The `hc rm` calls of the helper for `address` after the kill, in the fake core."""
        t = core.terminals.get(address) or {}
        if created_ms is None:
            created_ms = t.get("created_ms")
        if pid is None:
            pid = t.get("pid")
        with mock.patch.object(handoff, "hc", core):
            handoff.remove_when_finished(address, space, seconds=0, pause=0, created_ms=created_ms, pid=pid)
        return [c[:2] for c in core.did("rm")]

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

    def test_a_confirmed_handoff_kills_only_the_own_terminal_as_the_last_step(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
        code, scripts = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t1")])
        self.assertEqual(core.calls[-1][:2], ("kill", "t1"))
        self.assertIsNone(_common.read_record("t1"))
        self.assertIn(("t1", "sp1"), [(h.address, h.space) for h in self.helpers if not h.after_kill])

    def test_a_second_prompt_that_was_sent_and_then_met_a_question_kills_the_own_terminal(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
        blocked = _common.CONTRACT["ask"]["blocked_line_prefix"] + " the target stopped on a question or an approval."
        code, _ = self.handoff(core, replies=((0, f"{MARKER} first step"), (4, blocked)))
        self.assertEqual(code, EXIT["done"])
        self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t1")])
        with open(os.path.join(self.home, "handoffs.jsonl"), encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["status"] for line in f], ["recorded"])

    def test_no_job_preserves_exit_hooks_and_retries_only_after_failure(self):
        for refused in (False, True):
            with self.subTest(refused=refused):
                coordinator_record("t1")
                core = FailingCore(terminal("t1", role="coordinator"), fail="kill" if refused else None,
                                   answer=(1, None, "refused"))
                def stop(_):
                    self.assertTrue(core.did("kill"))
                    return True
                with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda _: [],
                                         start_watchdog=lambda *a: object()), \
                        mock.patch.object(handoff, "release_watchdog", return_value=True) as retry, \
                        mock.patch.object(handoff, "freeze", side_effect=stop) as freeze:
                    code, _ = self.handoff(core)
                self.assertEqual(code, EXIT["close_failed"] if refused else EXIT["done"])
                self.assertEqual((freeze.called, retry.called), (refused, refused))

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

    def test_a_handoff_from_a_hand_opened_terminal_starts_in_the_folder_of_the_agent(self):
        # The owner opened a shell in /work/proj, went to another folder and started the agent there.
        coordinator_record("t1")
        me = dict(terminal("t1", role="coordinator"), argv=["/bin/bash"], pid=4242)
        with mock.patch.object(handoff, "agent_folder", lambda root: {4242: "/work/agent"}.get(root)):
            code, _ = self.handoff(FakeCore(me, terminal("t2")))
        self.assertEqual(code, EXIT["done"])
        cmd = self.spawns[-1]
        self.assertEqual(cmd[cmd.index("--cwd") + 1], "/work/agent")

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

    def test_a_start_prompt_without_the_marker_rolls_back_only_the_candidate(self):
        coordinator_record("t1")
        core = FakeCore(terminal("t1", role="coordinator"), terminal("t2"))
        code, _ = self.handoff(core, replies=((0, "I read the file."),))
        self.assertEqual(code, EXIT["not_accepted"])
        self.assertEqual([c[:2] for c in core.did("kill")], [("kill", "t9")])
        self.assertIsNotNone(_common.read_record("t1"))
        self.assertEqual(self.helpers, [])

    def test_spawn_failure_with_a_pane_id_rolls_it_back_before_sending_any_prompt(self):
        coordinator_record("t1")
        candidate = json.dumps({"pane_id": "t9", "name": "candidate"})
        marker = _common.CONTRACT["spawn"]["started_line_prefix"] + candidate
        for rc, stdout, stderr in ((1, candidate, "role prompt not confirmed"), (-9, "", marker), (0, "", marker)):
            with self.subTest(rc=rc):
                core = FakeCore(terminal("t1", role="coordinator"))

                def spawn(*_, **kwargs):
                    core.terminals["t9"] = dict(terminal("t9", role="coordinator", name="candidate"), parent="t1")
                    coordinator_record("t9", name="candidate", owner_pane_id="t1", self=False)
                    return types.SimpleNamespace(returncode=rc, stderr=stderr, stdout=stdout)

                with mock.patch.object(handoff.subprocess, "run", side_effect=spawn) as run:
                    code, out = self.run_main(handoff, core, core.terminals["t1"],
                                              ["handoff.py", "--file", self.file, "--harness", "agy"])
                self.assertEqual((code, run.call_count), (EXIT["spawn_failed"], 1), out)
                self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                self.assertIsNone(_common.read_record("t9"))
                self.assertIsNotNone(_common.read_record("t1"))

    def test_failed_commit_restores_only_after_verified_candidate_exit(self):
        for closed in (True, False):
            with self.subTest(closed=closed):
                coordinator_record("t1")
                core = LayoutCore(terminal("t1", role="coordinator"))  # kill returns while the candidate is still live
                def finish(_):
                    self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                    core.terminals["t9"]["state"] = "finished"
                def refuse(*_, **kw):
                    self.assertIsNone(_common.core_role(core.terminals["t1"]))
                    self.assertIsNone(_common.read_record("t1"))
                    raise OSError("full")
                with mock.patch.object(handoff, "record_handoff", side_effect=refuse), \
                        mock.patch.object(handoff, "ROLLBACK_SECONDS", 10 if closed else 0), \
                        mock.patch.object(handoff.time, "sleep", side_effect=finish):
                    code, calls = self.handoff(core)
                self.assertEqual((code, calls.count("ask.py")), (EXIT["record_failed"], 1))
                self.assertEqual(_common.core_role(core.terminals["t1"]), "coordinator" if closed else None)
                self.assertEqual(bool(_common.read_record("t1")), closed)
                self.assertEqual([c[1] for c in core.did("kill")], ["t9"])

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
        with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda _: [job],
                                 alive=lambda *_: True, start_watchdog=lambda *a, **kw: watch, record_handoff=interrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.handoff(core)
        self.assertTrue(watch.stdin.close.called)
        self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
        self.assertIsNone(_common.read_record("t9"))
        self.assertEqual(_common.read_record("t1"), saved)
        self.assertEqual(_common.core_role(core.terminals["t1"]), "coordinator")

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

    def test_old_agy_retires_after_uncertain_work_delivery_and_rechecks_a_failed_close(self):
        class Retry(FakeCore):
            def __call__(self, *args, timeout=None):
                if args[0] == "kill" and not self.did("kill"):
                    self.calls.append(args)
                    return 5, None, "unknown"
                return super().__call__(*args, timeout=timeout)
        coordinator_record("t1", harness="agy")
        core = Retry(dict(terminal("t1", role="coordinator"), pid=123, status={"app": "antigravity", "state": "working"}))
        code, calls = self.handoff(core, replies=((0, MARKER), (5, "")))
        self.assertEqual((code, calls.count("ask.py")), (EXIT["send_failed"], 2))
        self.assertEqual([c[1] for c in core.did("kill")], ["t1", "t1"])
        self.assertIsNone(_common.read_record("t1"))
        with open(os.path.join(self.home, "handoffs.jsonl"), encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["status"] for line in f], ["recorded", "failed"])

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
                        mock.patch.object(handoff, "long_commands", lambda a: list(jobs)), \
                        mock.patch.object(handoff, "alive", lambda pid, start: True), \
                        mock.patch.object(handoff, "JOB_POLL", 0.01), \
                        mock.patch.object(handoff.time, "monotonic", side_effect=[100.0, 102.0]), \
                        (extra_patch or mock.patch.object(handoff, "freeze", side_effect=AssertionError("must not freeze"))):
                    code, calls = self.handoff(core, extra=("--job-wait", "1"))
                self.assertEqual((code, calls, core.did("run"), core.did("label"), core.did("kill")),
                                 (EXIT["jobs_running"], [], [], [], []))
                with open(self.file, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)

    def test_protection_refusals_preserve_jobs_and_never_close_old_pane(self):
        job = dict(pid=555, start=77, started="job-start", command="job-command", out=["job-output"], plan="free")
        for failure in ("label", "stop", "watcher", "ack", "double"):
            with self.subTest(failure=failure):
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
                with mock.patch.multiple(handoff, agent_process=lambda _: (1234, 1), long_commands=lambda _: [job],
                                         start_watchdog=lambda *a, **k: watch, alive=lambda *_: True,
                                         freeze=lambda _: failure != "stop", record_handoff=journal,
                                         release_watchdog=lambda *a: failure not in ("ack", "double")), \
                        mock.patch.object(handoff, "send_second", return_value=(failure != "double", "lost")) as send:
                    code, calls = self.handoff(core, extra=("--job-limit", "12345"))
                self.assertNotIn("t1", [c[1] for c in core.did("kill")])
                self.assertEqual(send.call_count, int(failure != "label"))
                self.assertEqual(code, EXIT["record_failed" if failure == "label" else
                                            "send_failed" if failure == "double" else "close_failed"])
                with open(self.file) as f:
                    text = f.read()
                for field in ("555", "job-start", "job-command", "job-output", "12345"):
                    self.assertIn(field, text)
                if failure == "label":
                    self.assertFalse(os.path.exists(os.path.join(self.home, "handoffs.jsonl")))
                    self.assertEqual([c[1] for c in core.did("kill")], ["t9"])
                if failure == "double":
                    self.assertIn("unconfirmed", self.last_out)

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

    def test_ordinary_close_failure_does_not_mask_delivery_failure(self):
        coordinator_record("t1")
        core = FailingCore(terminal("t1", role="coordinator"), fail="kill", answer=(1, None, "refused"))
        code, calls = self.handoff(core, replies=((0, MARKER), (5, "")))
        self.assertEqual((code, calls.count("ask.py")), (EXIT["send_failed"], 2))
        self.assertIn("closure", self.last_out)
        with open(os.path.join(self.home, "handoffs.jsonl")) as f:
            self.assertEqual([json.loads(line)["status"] for line in f], ["recorded", "failed"])

    def test_uncopied_or_unknown_question_keeps_the_original(self):
        for failure in ("read", "empty", "write", "status"):
            with self.subTest(failure=failure):
                coordinator_record("t1")
                core = FailingCore(terminal("t1", role="coordinator"), fail="read",
                                   answer=(1, None, "diagnostic-marker") if failure == "read" else
                                   (0, None, "  " if failure == "empty" else "Pending decision?"))
                core.terminals["t1"]["status"]["state"] = "blocked"
                write, append = handoff.write_file, handoff.record_handoff
                def save(path, text):
                    if failure == "write" and "Pending decision?" in text:
                        raise OSError("full")
                    write(path, text)
                def record(*args, **kwargs):
                    if failure == "status":
                        core.timeout_get.add("t1")
                    return append(*args, **kwargs)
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

    def test_unknown_and_unsupported_scans_refuse_before_spawn(self):
        for platform, coverage in (("linux", "unknown"), ("darwin", "unsupported")):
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

    def test_missing_delivery_proof_preserves_retired_pane(self):
        # The only journal entry that succeeds is acceptance. Neither a note error nor a failed failure append
        # permits cleanup or gives the old coordinator another turn.
        append = handoff.record_handoff

        def record(*args, **kwargs):
            if args[4] == "failed":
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
                self.assertEqual(code, EXIT["send_failed"])
                self.assertIsNone(_common.read_record("t1"))
                self.assertEqual(core.terminals["t1"]["labels"]["skill.role"], handoff.RETIRED_ROLE)
                self.assertIsNotNone(_common.read_record("t9"))

    def test_job_close_receipt_follows_delivery_or_failure_append(self):
        job = {"pid": 555, "start": 77, "started": "-", "command": "build", "out": ["/tmp/result"], "plan": "free"}
        append = handoff.record_handoff
        for delivered, writable in ((True, True), (False, True), (False, False)):
            with self.subTest(delivered=delivered, writable=writable):
                events = []
                def record(*args, **kwargs):
                    if args[4] == "failed" and not writable:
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
                with mock.patch.multiple(handoff, agent_process=lambda root: (1234, 1), long_commands=lambda _: [job],
                                         alive=lambda *_: True, freeze=lambda _: True, start_watchdog=lambda *a, **k: watch,
                                         send_second=deliver, record_handoff=record,
                                         release_watchdog=lambda w, result: events.append(result) or True):
                    code, _ = self.handoff(core)
                expected = ["recorded", "send"] + ([b"D"] if delivered else ["failed", b"F"] if writable else [])
                self.assertEqual(events, expected)
                self.assertEqual(code, EXIT["done"] if delivered else EXIT["send_failed"])
                self.assertFalse(core.did("kill"))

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
                                 long_commands=lambda _: [job], alive=lambda p, s: p in running,
                                 start_watchdog=lambda *a, **k: watch, core_screen=lambda *_, **kw: "Proceed with release?"), \
                mock.patch.object(handoff, "send_second", return_value=(True, "")) as send:
            code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])
        self.assertEqual(send.call_args.args[0], "t9")
        with open(self.file, encoding="utf-8") as f:
            notes = f.read()
        self.assertNotIn(job["command"], notes)
        self.assertIn("Proceed with release?", notes)

    def test_helper_requires_scope_and_result_before_guarded_close(self):
        # Only the verified sender supplies a result. EOF represents a lost sender or the end of the bounded wait.
        spec = ["t1", "sp1", 1234, 1, [1234, 1], [999, 2], [[555, 77]], 1, 60]
        old = dict(terminal("t1", role=handoff.RETIRED_ROLE), created_ms=1, pid=1234)
        for scope, result, running, role, expected in (
                (False, b"D", False, handoff.RETIRED_ROLE, False),
                (True, b"", False, handoff.RETIRED_ROLE, False),
                (True, b"D", False, "worker", False),
                (True, b"D", False, handoff.RETIRED_ROLE, True),   # last job ends
                (True, b"F", True, handoff.RETIRED_ROLE, True)):  # job reaches its limit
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
        spec = ["t1", "sp1", 1234, 1, [1234, 1], [999, 2], [], 1, 60]
        old = dict(terminal("t1", role=handoff.RETIRED_ROLE), created_ms=1, pid=1234)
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

    def test_the_new_coordinator_after_an_unnamed_first_one_gets_number_2(self):
        coordinator_record("t1")
        code, run = self.spawn_run(terminal("t1"), "coordinator")
        self.assertEqual(code, 0)
        self.assertEqual(run[run.index("--name") + 1], "proj-coordinator-2")

    def test_an_unlabeled_first_tab_pane_hands_off_after_init(self):
        core = FakeCore(terminal("t1", where="proj / 1"), terminal("t2"))
        init_code, init_out = self.run_main(init, core, core.terminals["t1"], ["init.py"])
        self.assertEqual((init_code, json.loads(init_out)["role"]), (0, "coordinator"))
        code, _ = self.handoff(core)
        self.assertEqual(code, EXIT["done"])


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

    def test_unproven_socket_users_are_jobs_but_pipe_helper_trees_are_excluded(self):
        # A fake agent with: (0) in-session pipe-stdin MCP helper + detached browser grandchild (Opus F1),
        # (1) unproven socket-stdin process, (2) skill script, (3) regular-file job (free),
        # and (4) piped-stdin + socket-stdout job (Astra A8, must stay and gate).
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
        self.assertEqual({j["pid"]: j["plan"] for j in jobs}, {kids[1]: "gate", kids[3]: "free", kids[4]: "gate"})


if __name__ == "__main__":
    unittest.main()

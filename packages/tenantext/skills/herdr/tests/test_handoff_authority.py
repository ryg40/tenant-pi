"""Ownership at the handoff boundary. Each driver has disposable terminals and private state."""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from harness_edition import full_edition
from unittest import mock

import test_core_handoff as fixture
import test_core_layout as layout
from test_handoff_recovery import snapshot

common, handoff = fixture._common, fixture.handoff


def probe(fault):
    case = fixture.CoreHandoff()
    case.setUp()
    root = Path(case.home)
    journal = root / "handoffs.jsonl"
    before = Path(case.file).read_bytes()
    old = dict(fixture.terminal("t1", role="coordinator"), pid=1234)
    task = dict(fixture.terminal("t2", role="worker"), parent="t1", pid=2345)
    core = fixture.FakeCore(old, task)
    fixture.coordinator_record("t1")
    saved = common.read_record("t1")
    fixture.coordinator_record("t2", role="worker", session="subagent", self=False, created_ms=task["created_ms"])
    answers = {}
    observed = {}
    fsync = os.fsync
    ask = handoff.ask
    close = fixture.load("close.py")

    def sync(fd):
        info = os.fstat(fd)
        if journal.exists() and journal.stat().st_size and not observed.get("fault"):
            # Fail on the acceptance journal, or on the directory sync after publication beside the attempt.
            is_journal = os.path.samestat(info, journal.stat())
            if is_journal:
                observed["journal_sync"] = True
            if ((fault == "journal" and is_journal) or
                    (fault == "publication" and observed.get("journal_sync") and stat.S_ISDIR(info.st_mode)
                     and not os.path.samestat(info, root.stat()))):
                observed["fault"] = True
                raise OSError("simulated sync failure")
        fsync(fd)
        if fault == "app-after-sync" and observed.get("journal_sync"):
            old["status"]["app"] = "pi"

    def check():
        return case.run_main(handoff, core, core.terminals["t9"], ["handoff.py", "--check-caller"])[0]

    def actions(phase):
        me = old if phase == "retired" else core.terminals["t9"]
        runs = {"close": lambda: case.run_main(close, core, me, ["close.py", "t2"])[0],
                "spawn": lambda: case.spawn_run(me, "worker", core=core)[0]}
        if phase == "retired":
            owner = dict(address=me["address"], created_ms=me["created_ms"])
            answers[phase, "owner"] = common.task_authority(dict(owner=owner, space="sp1"), me)[0]
        else:
            runs.update(handoff=check, init=lambda: case.run_main(fixture.init, core, me, ["init.py"])[0])
        for name, run in runs.items():
            files, start = snapshot(root), len(core.calls)
            code = run()
            mutations = {call[0] for call in core.calls[start:]} & {"run", "kill", "label", "rm"}
            answers[phase, name] = [code, files == snapshot(root), sorted(mutations)]

    def send(*args, **kwargs):
        pending = "candidate" not in observed
        if pending:
            observed["candidate"] = common.read_record("t9")
            if fault == "app":
                old["status"]["app"] = "pi"
            if fault == "guard":
                # Give an older launcher the same tagged input when exercising the parent.
                record = observed["candidate"]
                if "handoff_attempt" not in record:
                    common.write_record("t9", dict(record, handoff_attempt="a" * 32))
                actions("pending")
        else:
            observed["work"] = True
            if fault in ("guard", "retired"):
                actions("committed" if fault == "guard" else "retired")
        return ask(*args, **kwargs)

    def observe(data, pane):
        term = core.terminals[pane]
        return term if term["state"] == "live" else None

    try:
        with mock.patch.object(os, "fsync", sync), mock.patch.object(handoff, "ask", send), \
                mock.patch.object(handoff.attempts, "observe", observe):
            code, _ = case.handoff(core)
            if fault in ("guard", "retired"):
                return {f"{phase}:{name}": answer for (phase, name), answer in answers.items()}
            if fault == "archive":
                archive = root / "archive"
                archive.mkdir()
                for path in (root / "handoff-attempts", journal):
                    path.rename(archive / path.name)
                return dict(code=code, successor=check())
            new = core.terminals["t9"]
            report = io.StringIO()
            with contextlib.redirect_stdout(report):
                handoff.attempts.reconcile("--file", case.file)
            recovery = json.loads(report.getvalue())
            owner = dict(address="t1", created_ms=old["created_ms"])
            return dict(code=code, work=observed.get("work", False), killed=[c[1] for c in core.did("kill")],
                        retired=any(c[1] == "t1" for c in core.did("label")), old_role=common.core_role(old),
                        restored=common.read_record("t1") == saved and Path(case.file).read_bytes() == before,
                        candidate=check(), successor=common._journal_successor(observed["candidate"], owner, new),
                        authority=common.task_authority(dict(owner=owner, space="sp1"), new, allow_ended=False)[0],
                        commitment=recovery.get("commitment"), outcome=recovery["outcome"])
    finally:
        case.doCleanups()


class Authority(unittest.TestCase):
    def driver(self, fault):
        with tempfile.TemporaryDirectory() as home:
            env = dict(HOME=home, PATH=home, TMPDIR=home, HERDR_SKILL_STATE_DIR=home + "/state")
            child = subprocess.run([sys.executable, "-B", __file__, fault], env=env, capture_output=True, timeout=30)
            self.assertEqual(child.returncode, 0, child.stderr.decode())
            return json.loads(child.stdout)

    @full_edition
    def test_sync_failure_transfers_authority_only_after_publication(self):
        for fault, committed in (("journal", False), ("publication", True)):
            with self.subTest(fault=fault):
                result = self.driver(fault)
                self.assertEqual(result["code"], 7 if committed else 6)
                self.assertFalse(result["work"])
                self.assertEqual(result["outcome"], "failed")
                self.assertEqual(result["killed"], [] if committed else ["t9"])
                self.assertEqual(result["restored"], not committed)
                self.assertEqual(result["old_role"], None if committed else "coordinator")
                self.assertEqual(result["candidate"] == 0, committed)
                self.assertEqual(result["successor"], committed)
                self.assertEqual(result["authority"], committed)
                self.assertEqual(result["commitment"], "committed" if committed else "not committed")

    @full_edition
    def test_candidate_can_act_only_after_commit(self):
        results = self.driver("guard")
        for name, refusal in (("handoff", 2), ("init", 1), ("close", 1), ("spawn", 2)):
            with self.subTest(script=name):
                self.assertEqual(results["pending:" + name], [refusal, True, []])
                self.assertEqual(results["committed:" + name][0], 0)

    @full_edition
    def test_retired_caller_cannot_act_even_on_its_own_task(self):
        results = self.driver("retired")
        for name, refusal in (("spawn", 2), ("close", 1)):
            with self.subTest(script=name):
                self.assertEqual(results["retired:" + name], [refusal, True, []])
        with self.subTest(task="owner"):
            self.assertFalse(results["retired:owner"])

    @full_edition
    def test_changed_caller_app_prevents_retirement_and_close(self):
        for fault in ("app", "app-after-sync"):
            with self.subTest(fault=fault):
                result = self.driver(fault)
                self.assertEqual(result["code"], 6)
                self.assertEqual(result["commitment"], "not committed")
                self.assertEqual(result["killed"], ["t9"])
                self.assertFalse(result["work"])
                if fault == "app":
                    self.assertFalse(result["retired"])
                    self.assertTrue(result["restored"])

    @full_edition
    def test_successor_can_act_after_archive(self):
        result = self.driver("archive")
        self.assertEqual(result["code"], 0)
        self.assertEqual(result["successor"], 0)


class CandidateLaunch(fixture.CoreCase):
    @full_edition
    def test_spawn_tags_the_pending_record_and_terminal(self):
        me = fixture.terminal("t1", role="coordinator")
        core = fixture.FakeCore(me)
        fixture.coordinator_record("t1")
        path = Path(self.home) / "handoff.md"
        path.write_text("Open work.\n")
        key = "a" * 32
        argv = ["spawn.py", "--harness", "claude", "--role", "coordinator", "--model", "prov/m",
                "--cwd", self.home, "--handoff-file", str(path), "--handoff-attempt", key]
        with mock.patch.multiple(layout.spawn, app_wait=lambda *a, **kw: "idle", STATE_DIR=common.STATE_DIR,
                                 system_prompt=lambda *a, **kw: "prompt"):
            code, out = self.run_main(layout.spawn, core, me, argv)
        self.assertEqual(code, 0)
        self.assertEqual(common.read_record(json.loads(out)["pane_id"])["handoff_attempt"], key)
        self.assertEqual(layout.label(core.did("run")[0], "skill.handoff"), key)


if __name__ == "__main__":
    print(json.dumps(probe(sys.argv[1])))

"""Kill the whole driver group at the boundary of each externally visible handoff change."""
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import test_core_handoff as fixture

handoff, common = fixture.handoff, fixture._common


def driver(root, stop):
    """Only this disposable process writes the fake panes and transcript."""
    import ask

    file, transcript = str(root / "notes.md"), root / "pi.jsonl"
    old = dict(fixture.terminal("t1", role="coordinator"), pid=1234)
    core = fixture.FakeCore(old)
    fixture.coordinator_record("t1")
    found = dict(backend="core", terminal="t1", record=old, space="sp1", tab="tb1")
    Path(file).write_text("Open work.\n")

    def boundary(point):
        if stop == point:
            (root / "terminals").write_text(json.dumps(core.terminals))
            print("ready", flush=True)
            signal.pause()

    def spawn(opts, harness, cwd, path, sid):
        new = dict(fixture.terminal("t9", role="coordinator", name="proj-coordinator-2"),
                   pid=4567, parent="t1", status=dict(app="pi", state="done"))
        core.terminals["t9"] = new
        fixture.coordinator_record("t9", name=new["name"], owner_pane_id="t1", self=False, created_ms=new["created_ms"],
                                   harness=harness, handoff_file=path, handoff_attempt=opts["attempt"])
        transcript.write_text(json.dumps(dict(type="session", id=sid)) + "\n")
        boundary("launch")  # Even the spawn result has not reached the driver yet.
        return "t9", new["name"], 0

    def send(pane, prompt, timeout, harness, sid, pin=None):
        def append(role, content, key, parent):
            msg = dict(role=role, content=content, stopReason="stop")
            with transcript.open("a") as f:
                f.write(json.dumps(dict(type="message", id=key, parentId=parent, message=msg)) + "\n")

        if pin:
            append("user", prompt, "work", "reply")
            boundary("send")
            return 0, ""
        append("user", prompt, "start", None)
        append("assistant", handoff.MARKER + " read notes", "reply", "start")
        receiver, _, _ = ask.handoff_receiver(found, pane, harness, sid, str(transcript))
        identity, raw, _ = ask.handoff_snapshot(str(transcript))
        return 0, ask.handoff_binding(receiver, identity, raw)

    unlink, journal = os.unlink, handoff.record_handoff

    def remove(path, **kwargs):
        unlink(path, **kwargs)
        if path == common.record_path("t1"):
            boundary("unlink")

    def record(*args, **kwargs):
        path = journal(*args, **kwargs)
        boundary("journal")
        return path

    def transport(*args, **kwargs):
        reply = core(*args, **kwargs)
        if args[0] == "label":
            boundary("retire")
        return reply

    with mock.patch.object(common, "hc", transport), mock.patch.object(os, "unlink", remove), \
            mock.patch.multiple(handoff, hc=transport, spawn=spawn, ask=send, record_handoff=record,
                                agent_process=lambda *_: None, scan_jobs=lambda *_, **__: ("no_jobs", [], "")):
        handoff.transfer(handoff.parse(["--file", file, "--harness", "pi"]), found, *handoff.check_caller(found))


def snapshot(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).digest()
            for p in root.rglob("*") if p.is_file()}


def kill_helper(pid):
    if common.process_start(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class Recovery(unittest.TestCase):
    def test_group_kill_preserves_read_only_recovery(self):
        phases = {"launch": "launch", "retire": "accepted", "unlink": "excluding",
                  "journal": "excluded", "send": "sending"}
        for point, phase in phases.items():
            with self.subTest(point=point), tempfile.TemporaryDirectory() as folder, \
                    tempfile.TemporaryDirectory(dir="/tmp") as sock_dir:
                root = Path(folder)
                env = dict(HOME=folder, PATH=str(root), HC_SOCKET=str(Path(sock_dir) / "core"), HC_TERMINAL_ID="t1",
                           HERDR_SKILL_STATE_DIR=str(root / "state"))
                # A CLI lookup could start a core. Trap it as well as any attempt to mutate the fake server.
                for tool in ("hc", "herdr-core", "herdr"):
                    (root / tool).write_text('#!/bin/sh\necho cli >> "$HOME/calls"\nexit 1\n')
                    (root / tool).chmod(0o700)
                with subprocess.Popen([sys.executable, "-B", __file__, folder, point], env=env, start_new_session=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0) as child:
                    try:
                        deadline = time.monotonic() + 15
                        while select.select([child.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                            line = child.stdout.readline()
                            self.assertTrue(line, "driver exited before the requested boundary")
                            if line.strip() == b"ready":
                                break
                        else:
                            self.fail("driver did not reach the requested boundary")
                    finally:
                        if child.poll() is None:
                            os.killpg(child.pid, signal.SIGKILL)
                    self.assertEqual(child.wait(10), -signal.SIGKILL)

                terminals = json.loads((root / "terminals").read_text())
                calls = []

                class Server(socketserver.StreamRequestHandler):
                    def handle(self):
                        request = json.loads(self.rfile.readline())
                        calls.append(request)
                        pane = request["params"].get("terminal")
                        self.wfile.write(json.dumps(dict(jsonrpc="2.0", id=request["id"], result=terminals.get(pane))).encode()
                                         + b"\n")

                def inspect(option, value):
                    cmd = [sys.executable, "-B", handoff.__file__, "--reconcile", option, value]
                    result = subprocess.run(cmd, env=env, capture_output=True, timeout=20)
                    self.assertEqual(result.returncode, 0, "no recovery report")
                    return json.loads(result.stdout)

                with socketserver.UnixStreamServer(env["HC_SOCKET"], Server) as server:
                    worker = threading.Thread(target=server.serve_forever, args=(0.02,))
                    worker.start()
                    try:
                        before = snapshot(root)
                        result = inspect("--file", root / "notes.md")
                        self.assertRegex(result["attempt"], "^[0-9a-f]{32}$")
                        self.assertEqual(result["phase"], phase)
                        self.assertEqual(result["candidate"], "t9")
                        self.assertEqual(result["candidate_state"], "present")
                        self.assertEqual(result["old_state"], "coordinator" if point == "launch" else "retired")
                        self.assertEqual(result["acceptance"] == "recorded", point in ("journal", "send"))
                        self.assertEqual(result["delivery"] == "proven", point == "send")
                        self.assertEqual(inspect("--attempt", result["attempt"]), result)
                        self.assertEqual(snapshot(root), before)
                        self.assertTrue(all(r["method"] == "terminal.get" and not r["params"].get("caller") for r in calls))
                    finally:
                        server.shutdown()
                        worker.join()
        with self.subTest(point="Herdr 1 marker, the driver ended, commits while the report reads, or is unproven"):
            native = sys.platform  # CoreHandoff patches the shared sys module to linux
            case = fixture.CoreHandoff()
            case.setUp()
            self.addCleanup(case.doCleanups)
            # The identity of the driver and its end are real process reads: they need the platform of this machine.
            platform = mock.patch.object(common.sys, "platform", native)
            platform.start()
            self.addCleanup(platform.stop)
            attempts, marker, me = handoff.attempts, Path(common.retired_path("t1")), common.this_process()

            def removal_named(mode):
                """Does the report of a Herdr 1 driver that stopped between the marker and the record unlink name the
                removal of the marker?"""
                fixture.coordinator_record("t1")
                data = attempts.begin(case.file, "herdr1", "sp1", "t1", dict(pid=me["pid"], start=me["start"], agent="claude"),
                                      "claude", None, time.time())
                driver = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
                self.addCleanup(lambda: driver.poll() is None and (driver.kill(), driver.wait()))
                identity = dict(common.this_process(), pid=driver.pid, start=common.process_start(driver.pid))
                self.assertIsNotNone(identity["start"])
                if mode == "another host name":
                    identity["host"] += "-renamed"
                elif mode == "a damaged boot, the driver runs":
                    identity["boot"] = 42
                elif mode == "a numeric start, the driver runs":
                    identity["start"] = json.loads(identity["start"])  # the same number, not the text that is written
                elif mode == "a padded start, the driver runs":
                    identity["start"] = "0" + identity["start"]  # the same number in a form that no writer gives
                attempts.save(data, "excluding", driver=identity,
                              candidate=dict(pane="t9", name="new", created=time.time(), created_ms=None, pid=4242))
                attempts.publish(marker, data["attempt"])

                def end():
                    driver.kill()
                    driver.wait()

                if mode in ("ended", "another host name"):
                    end()

                def observe(_, pane):
                    if pane == "t1":
                        return dict(pane_id=pane, workspace_id="sp1")
                    if mode == "commits while the report reads" and driver.poll() is None:  # after the old pane read
                        os.unlink(common.record_path("t1"))
                        attempts.save(data, "excluded")
                        handoff.record_handoff(case.file, "t1", "t9", "new", "recorded", attempt=data["attempt"],
                                               commit=data)
                        end()
                    return None

                with mock.patch.object(attempts, "observe", observe), \
                        mock.patch.object(common, "_run_json", fixture.herdr1_cli({"t1": me["pid"]})):
                    report = attempts.report(attempts.read_attempt(case.file, data["attempt"]))
                return str(marker) in report["next"]

            modes = ("ended", "commits while the report reads", "another host name", "a damaged boot, the driver runs",
                     "a numeric start, the driver runs", "a padded start, the driver runs")
            self.assertEqual([removal_named(mode) for mode in modes], [True, False, False, False, False, False])

    def test_the_harness_process_of_a_herdr1_pane_is_the_one_verified_program(self):
        me, child = os.getpid(), subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (child.kill(), child.wait()))

        def found(agent, *processes):
            info = dict(foreground_process_group_id=me, foreground_processes=[
                dict(pid=pid, name=name, argv=argv) for pid, name, argv in processes])
            with mock.patch.object(common, "herdr1_processes", lambda pane: (info, "")):
                return common.with_agent_pid(dict(pane_id="w:p", agent=agent))

        native, helper = (me, "claude", ["/bin/claude"]), (child.pid, "claude", ["/bin/claude", "mcp"])
        for case, agent, processes, pid in (
                ("native", "claude", [native], me),
                ("its MCP server", "claude", [helper, native], me),
                ("a launcher script that stays", "pi", [(me, "pi", ["/bin/sh", "/opt/bin/pi"]), (child.pid, "pi", ["pi"])], child.pid),
                ("Node", "pi", [(me, "MainThread", ["node", "--import", "x", "/opt/bin/pi"])], me),
                ("the agy alias", "agy", [(me, "antigravity-cli", ["/opt/antigravity-cli"])], me),
                ("another program", "pi", [(me, "node", ["node", "/srv/mcp.mjs", "pi"])], None),
                ("a launcher script alone", "pi", [(me, "pi", ["/bin/bash", "-e", "/opt/bin/pi"])], None),
                ("two", "pi", [(me, "node", ["node", "/opt/bin/pi"]), (child.pid, "pi", ["pi"])], None)):
            with self.subTest(case=case):
                self.assertEqual(found(agent, *processes)["pid"], pid)
        with self.subTest(case="stopped"):
            self.assertEqual(found("claude", helper)["pid"], child.pid)
            child.send_signal(signal.SIGSTOP)
            os.waitpid(child.pid, os.WUNTRACED)
            self.assertIsNone(found("claude", helper)["pid"])

    def test_launch_keeps_success_when_a_helper_holds_stdout(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "spawn.py"
            pid_file = Path(folder) / "helper"
            record = json.dumps(dict(pane_id="t9", name="successor"))
            script.write_text(
                "import pathlib, subprocess, sys\n"
                "print(sys.argv[1], flush=True)\n"
                "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stderr=subprocess.DEVNULL)\n"
                "pathlib.Path(sys.argv[2]).write_text(str(helper.pid))\n")
            start = time.monotonic()
            try:
                result = handoff.launch([sys.executable, str(script), record, str(pid_file)], timeout=20)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, record + "\n")
                self.assertLess(time.monotonic() - start, 15)
                self.assertIsNotNone(common.process_start(int(pid_file.read_text())))
            finally:
                if pid_file.exists():
                    kill_helper(int(pid_file.read_text()))

    def test_launch_timeout_stops_the_grandchild(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "spawn.py"
            script.write_text(
                "import subprocess, sys, time\n"
                "helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                "core = subprocess.Popen([sys.executable, '-c', 'import os, time; os.setsid(); time.sleep(30)'])\n"
                "print(helper.pid, core.pid, flush=True)\n"
                "time.sleep(30)\n")
            result = handoff.launch([sys.executable, str(script)], timeout=2)
            pid, detached = map(int, result.stdout.split())
            try:
                self.assertEqual(result.returncode, 124)
                # The system may not have reaped the helper yet. A zombie cannot change a pane.
                deadline = time.monotonic() + 2
                while common.process_start(pid) and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertIsNone(common.process_start(pid))
                # The helper can exit while a kill of its sibling is still pending.
                time.sleep(0.5)
                self.assertIsNotNone(common.process_start(detached))
            finally:
                kill_helper(pid)
                kill_helper(detached)

    def test_torn_journal_tail_does_not_hide_the_next_acceptance(self):
        with tempfile.TemporaryDirectory() as folder:
            file = str(Path(folder) / "notes.md")
            (Path(folder) / "handoffs.jsonl").write_bytes(b'{"status":"rec')
            handoff.record_handoff(file, "t1", "t2", "successor", "recorded")
            record = dict(handoff_file=file, owner_pane_id="t1")
            self.assertTrue(common._journal_successor(record, dict(address="t1"), dict(address="t2")))

    def test_one_work_outcome_belongs_to_each_acceptance(self):
        case = fixture.CoreHandoff()
        case.setUp()
        self.addCleanup(case.doCleanups)
        expected = {}
        for mode, outcome in (("exact", "delivered"), ("unrelated", "unknown")):
            code, _ = case.receipt_case("pi", mode)
            self.assertEqual(code, 0 if mode == "exact" else 11)
            rows = [json.loads(line) for line in (Path(case.home) / "handoffs.jsonl").read_text().splitlines()]
            key = next(row["attempt"] for row in reversed(rows) if row["status"] == "recorded")
            self.assertNotIn(key, expected)
            expected[key] = outcome
            self.assertCountEqual([(r["attempt"], r["status"]) for r in rows if r["status"] != "recorded"],
                                  expected.items())


if __name__ == "__main__":
    driver(Path(sys.argv[1]), sys.argv[2])

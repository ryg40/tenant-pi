"""handoff.py closes the calling coordinator pane after the new pane accepts and the script records the transfer.

The fakes replace `herdr`, spawn.py and ask.py. No Herdr server is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

from harness_edition import copy_edition_markers, full_edition
from test_handoff_cleanup import wait_observers

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(SKILL, "contract.json"), encoding="utf-8") as _f:
    CONTRACT = json.load(_f)

# The fake herdr CLI. It logs each call; a close also logs whether the record of the handoff exists.
FAKE_HERDR = '''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
log = os.environ["FAKE_LOG"]
def out(result): print(json.dumps({"result": result}))
with open(log, "a") as f:
    f.write(json.dumps({"herdr": a[:3]}) + "\\n")
if a[:2] == ["agent", "get"]:
    # The keys of Herdr 0.9.5: no process number here.
    out({"agent": {"pane_id": a[2], "agent": "claude", "agent_status": "idle", "workspace_id": "w", "tab_id": "t1",
                   "agent_session": {"agent": "claude", "kind": "id", "source": "herdr:claude", "value": "s-one"},
                   "terminal_id": "term_1", "cwd": os.environ.get("FAKE_AGENT_CWD")}})
elif a[:2] == ["pane", "process-info"]:
    # FAKE_REPLACED: when the candidate gets another process. "accepted": after its acceptance. "last read": during the
    # read of the caller directly before the marker (the journal has the row). "lost" and "never": no process is found.
    # "bad attempt": no other process; at that last read the attempt file becomes a folder.
    # "behind": the candidate is stopped, so the shell (here the test, its parent) is in front.
    when, pid = os.environ.get("FAKE_REPLACED"), int(os.environ["FAKE_PID"])
    swapped = os.path.join(os.path.dirname(log), "swapped")
    journal = os.path.join(os.environ["FAKE_DIR"], "handoffs.jsonl")
    accepted = open(os.path.join(os.path.dirname(log), "ask-calls")).read() != "0"
    rows = open(journal).read().splitlines() if os.path.exists(journal) else []
    last = json.loads(rows[-1]) if rows else {}
    if a[3] == "w:old" and last.get("status") == "recorded":
        if when == "last read":
            open(swapped, "w").close()
        attempt = os.path.join(os.environ["FAKE_DIR"], "handoff-attempts", last["attempt"] + ".json")
        if when == "bad attempt" and os.path.isfile(attempt):  # its next write, directly after the marker, fails
            os.unlink(attempt)
            os.mkdir(attempt)
    if a[3] == "w:new":
        pid = int(os.environ.get("FAKE_NEW_PID", pid))
        if when == "accepted" and accepted or os.path.exists(swapped):
            pid = int(os.environ["FAKE_OTHER_PID"])
        if when == "never" or when == "lost" and accepted:
            pid = 0
    behind = a[3] == "w:new" and when == "behind" and accepted
    if behind:
        pid = 0
    shell = int(os.environ["FAKE_PID"]) if behind else 100
    out({"process_info": {"pane_id": a[3], "shell_pid": shell, "foreground_process_group_id": pid or (shell if behind else 99),
                          "foreground_processes": [{"pid": pid, "name": "claude", "argv": ["/bin/claude"]}][:pid]
                          + [{"pid": 124, "name": "uv", "argv": ["/usr/bin/uv"]}]}})
elif a[:2] == ["pane", "get"]:
    if os.path.exists(os.path.join(os.environ["FAKE_DIR"], a[2] + "-closed")):
        print(json.dumps({"error": {"code": "pane_not_found"}})); sys.exit(3)
    out({"pane": {"pane_id": a[2], "workspace_id": "w"}})
elif a[:2] == ["pane", "list"]:
    out({"panes": [{"pane_id": "w:old", "tab_id": "t1", "agent": "claude", "agent_status": "idle", "cwd": "/w"},
                   {"pane_id": "w:task", "tab_id": "t2", "agent": "pi", "agent_status": "working", "cwd": "/w"}]})
elif a[:2] == ["agent", "list"]:
    out({"agents": [{"pane_id": "w:task", "name": "proj-worker-1"}]})
elif a[:2] == ["tab", "list"]:
    out({"tabs": [{"tab_id": "t1", "label": "coordinator"}, {"tab_id": "t2", "label": "worker"}]})
elif a[:2] == ["pane", "close"]:
    open(os.path.join(os.environ["FAKE_DIR"], a[2] + "-closed"), "w").close()
    record = os.path.join(os.environ["FAKE_DIR"], "handoffs.jsonl")
    with open(log, "a") as f:
        f.write(json.dumps({"close": a[2], "record_present": os.path.exists(record)}) + "\\n")
    out({})
else:
    out({})
'''

# The fake spawn.py logs its arguments. handoff.py imports spawn for the reader of the roles section: an import gets
# the real module, a copy beside it (spawn_real.py).
FAKE_SPAWN = '''#!/usr/bin/env python3
import json, os, sys
if __name__ != "__main__":
    real = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spawn_real.py")
    with open(real, encoding="utf-8") as f:
        exec(compile(f.read(), real, "exec"))
else:
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"spawn": sys.argv[1:]}) + "\\n")
    import time
    closed = os.path.join(os.environ["FAKE_DIR"], "candidate-closed")
    if os.path.exists(closed): os.unlink(closed)
    record = dict(name="proj-coordinator-2", pane_id="w:new", owner_pane_id="w:old", workspace_id="w",
                  session="primary", role="coordinator", created_at_epoch=time.time(),
                  handoff_attempt=sys.argv[sys.argv.index("--handoff-attempt") + 1],
                  harness=sys.argv[sys.argv.index("--harness") + 1], handoff_file=sys.argv[sys.argv.index("--handoff-file") + 1])
    with open(os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "panes", "w_new.json"), "w") as f:
        json.dump(record, f)
    if os.environ.get("FAKE_LOCKED") == "spawn":  # no write and no lookup in the attempts folder from now on (run)
        folder = os.path.join(os.environ["FAKE_DIR"], "handoff-attempts")
        os.rename(folder, folder + ".away")
        os.symlink(folder, folder)  # a link to itself stops root too, a file mode does not
    print(json.dumps(record))
'''

# The fake ask.py counts its calls: call 1 is the start prompt, call 2 the second prompt. handoff.py imports ask for the
# binding of the acceptance: here it is the process alone (test_core_handoff.py has the real one).
FAKE_ASK = '''#!/usr/bin/env python3
import json, os, sys
def handoff_snapshot(path): return path, b"x", False
def receiver_identity(core, target, *_): return target["pid"], None, "/transcript"
def handoff_binding(receiver, file, data): return ["/transcript", 1, f"{receiver:064x}"]
def main():
    counter = os.path.join(os.path.dirname(os.environ["FAKE_LOG"]), "ask-calls")
    calls = (int(open(counter).read()) if os.path.exists(counter) else 0) + 1
    open(counter, "w").write(str(calls))
    code = int(os.environ.get("FAKE_ASK_EXIT" if calls == 1 else "FAKE_ASK2_EXIT", "0"))
    request = sys.argv[sys.argv.index("--text") + 1].split()[1].rstrip(".")
    note = os.environ.get("FAKE_ASK2_NOTE", "")
    pin = handoff_binding(int(os.environ["FAKE_PID"]), None, None)
    if calls == 1 and code == 0:
        reason = "accepted"
    elif calls == 2 and (not note or note.startswith("BLOCKED:")):
        reason = "question" if code == 4 else "received"
    elif note.startswith("nothing was typed"):
        reason, pin, code = note, None, 5
    else:
        reason, pin, code = "no turn", None, 5
    if calls == 2 and os.environ.get("FAKE_LOCKED") == "ask":  # as in the fake spawn.py
        folder = os.path.join(os.environ["FAKE_DIR"], "handoff-attempts")
        os.rename(folder, folder + ".away")
        os.symlink(folder, folder)
    if calls == 2 and os.environ.get("FAKE_LOCKED") == "records":  # a folder is where write_record of handoff.py writes
        os.mkdir(os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "panes", f"w_old.json.{os.getppid()}.tmp"))
    print(json.dumps(["w:new", request, reason, pin, "/transcript"]))
    sys.exit(code)
if __name__ == "__main__":
    main()
'''


RECORD = {"pane_id": "w:old", "role": "coordinator", "harness": "claude", "workspace_id": "w", "session": "primary"}


def write_record(state, cwd=None):
    with open(os.path.join(state, "panes", "w_old.json"), "w", encoding="utf-8") as f:
        json.dump(dict(RECORD, cwd=cwd) if cwd else RECORD, f)


def fixture(root):
    """A copy of the skill with fake spawn.py and ask.py, a fake herdr on PATH, and a coordinator record."""
    scripts = os.path.join(root, "skill", "scripts")
    os.makedirs(scripts)
    for name in ("handoff.py", "handoff_attempt.py", "_common.py", "role_models_text.py", "handoff_text.py", "free_review.py",
                 "goal_carry.py", "model_table.py"):
        shutil.copy(os.path.join(SKILL, "scripts", name), scripts)
    shutil.copy(os.path.join(SKILL, "scripts", "spawn.py"), os.path.join(scripts, "spawn_real.py"))
    copy_edition_markers(scripts)
    for name in ("contract.json", "roles.json"):
        shutil.copy(os.path.join(SKILL, name), os.path.join(root, "skill"))
    bin_dir = os.path.join(root, "bin")
    os.makedirs(bin_dir)
    os.symlink(sys.executable, os.path.join(bin_dir, "python3"))
    for path, text in ((os.path.join(bin_dir, "herdr"), FAKE_HERDR), (os.path.join(scripts, "spawn.py"), FAKE_SPAWN),
                       (os.path.join(scripts, "ask.py"), FAKE_ASK)):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, 0o700)
    state = os.path.join(root, "state")
    os.makedirs(os.path.join(state, "panes"))
    write_record(state)
    session = os.path.join(root, "session")
    os.makedirs(session)
    handoff = os.path.join(session, "handoff.md")
    with open(handoff, "w", encoding="utf-8") as f:
        f.write("# Handoff\n\nState of the work.\n")
    env = {"PATH": bin_dir, "HOME": root,
           "HERDR_ENV": "1", "HERDR_PANE_ID": "w:old", "HERDR_WORKSPACE_ID": "w", "HERDR_SKILL_STATE_DIR": state,
           "FAKE_LOG": os.path.join(root, "log.jsonl"), "FAKE_DIR": session,
           "FAKE_PID": str(os.getpid()), "FAKE_OTHER_PID": str(os.getppid())}
    return os.path.join(scripts, "handoff.py"), handoff, env


def run(script, handoff, env, *extra, cwd=None, **fake):
    env = dict(env, **fake)
    for pane in ("w:old", "w:new"):
        path = os.path.join(env["FAKE_DIR"], pane + "-closed")
        if os.path.exists(path):
            os.unlink(path)
    with open(os.path.join(os.path.dirname(env["FAKE_LOG"]), "ask-calls"), "w", encoding="utf-8") as f:
        f.write("0")  # each run starts with the start prompt
    p = subprocess.run([sys.executable, script, "--file", handoff, "--timeout", "5", *extra], env=env, cwd=cwd,
                       capture_output=True, text=True, timeout=120)
    folder = os.path.join(env["FAKE_DIR"], "handoff-attempts")
    if os.path.islink(folder):  # FAKE_LOCKED
        os.unlink(folder)
        os.rename(folder + ".away", folder)
    try:
        with open(env["FAKE_LOG"], encoding="utf-8") as f:
            log = [json.loads(line) for line in f]
    except OSError:
        log = []
    return p.returncode, p.stdout, [e for e in log if "close" in e]


def spawn_calls(env):
    """The arguments of each run of the fake spawn.py (the log of the fakes), oldest first."""
    try:
        with open(env["FAKE_LOG"], encoding="utf-8") as f:
            return [e["spawn"] for e in map(json.loads, f) if "spawn" in e]
    except OSError:
        return []


class Handoff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="herdr-handoff-test-")
        self.addCleanup(temp.cleanup)
        self.root = temp.name
        self.script, self.handoff, self.env = fixture(self.root)
        # The detached cleanup observer of a done handoff still writes the journal and the log of the fakes here.
        self.addCleanup(wait_observers, self.handoff)

    @full_edition
    def test_a_confirmed_handoff_records_first_and_closes_only_the_calling_pane(self):
        code, out, closes = run(self.script, self.handoff, self.env)
        self.assertEqual(code, 0, out)
        self.assertEqual(closes, [{"close": "w:old", "record_present": True}])
        self.assertFalse(self.tagged())

    @full_edition
    def test_no_acceptance_of_the_start_prompt_closes_only_the_candidate(self):
        code, out, closes = run(self.script, self.handoff, self.env, FAKE_ASK_EXIT="124")
        self.assertEqual((code, [c["close"] for c in closes]), (5, ["w:new"]), out)

    def assert_work_is_back(self, out):
        record = os.path.join(self.env["HERDR_SKILL_STATE_DIR"], "panes", "w_old.json")
        with open(record, encoding="utf-8") as f:
            self.assertEqual(json.load(f), RECORD)
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(record), "w_old.json.retired")))
        folder = os.path.join(self.env["FAKE_DIR"], "handoff-attempts")
        self.assertFalse([name for name in os.listdir(folder) if name.endswith(".commit")])
        with open(self.handoff, encoding="utf-8") as f:
            self.assertEqual(f.read(), "# Handoff\n\nState of the work.\n")
        self.assertIn("w:old has the work again. Continue there", out)

    def last_phase(self):
        folder = os.path.join(self.env["FAKE_DIR"], "handoff-attempts")
        newest = max((os.path.join(folder, name) for name in os.listdir(folder)), key=os.path.getmtime)
        with open(newest, encoding="utf-8") as f:
            return json.load(f)["last_phase"]

    @full_edition
    def test_a_process_that_did_not_accept_gets_no_ownership_and_stays_open(self):
        # The first guard refuses before the old pane loses its record, the last one directly before the marker.
        for when, phase in (("accepted", "excluding"), ("last read", "excluded")):
            with self.subTest(replaced=when):
                code, out, closes = run(self.script, self.handoff, self.env, FAKE_REPLACED=when)
                self.assertEqual((code, closes), (CONTRACT["handoff"]["exit"]["record_failed"]["code"], []), out)
                self.assertEqual(self.last_phase(), phase)
                self.assert_work_is_back(out)

    @full_edition
    def test_a_failure_before_the_work_prompt_is_typed_gives_the_work_back(self):
        refused = {"FAKE_ASK2_EXIT": "5", "FAKE_ASK2_NOTE": "nothing was typed: missing or changed acceptance transcript"}
        for fake in (refused, {"FAKE_REPLACED": "bad attempt"}):
            with self.subTest(fake=fake):
                with open(self.env["FAKE_LOG"], "w"):
                    pass
                code, out, closes = run(self.script, self.handoff, self.env, **fake)
                self.assertEqual((code, [c["close"] for c in closes]),
                                 (CONTRACT["handoff"]["exit"]["record_failed"]["code"], ["w:new"]), out)
                self.assert_work_is_back(out)
        with self.subTest("the record of the old pane cannot be written: the new pane keeps the work"):
            with open(self.env["FAKE_LOG"], "w"):
                pass
            code, out, closes = run(self.script, self.handoff, self.env, FAKE_LOCKED="records", **refused)
            self.assertEqual((code, closes), (CONTRACT["handoff"]["exit"]["delivery_unconfirmed"]["code"], []), out)
            self.assertIn("Only w:new owns the work.", out)
            folder = os.path.join(self.env["FAKE_DIR"], "handoff-attempts")
            self.assertEqual(len([name for name in os.listdir(folder) if name.endswith(".commit")]), 1)

    @full_edition
    def test_a_marker_that_cannot_be_looked_up_leaves_the_transfer_in_force(self):
        code, out, closes = run(self.script, self.handoff, self.env, FAKE_LOCKED="ask", FAKE_ASK2_EXIT="5",
                                FAKE_ASK2_NOTE="nothing was typed: missing or changed acceptance transcript")
        self.assertEqual((code, closes), (CONTRACT["handoff"]["exit"]["delivery_unconfirmed"]["code"], []), out)
        self.assertIn("Only w:new owns the work.", out)

    @full_edition
    def test_a_rollback_closes_a_started_pane_only_with_proof_of_its_process(self):
        stopped = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (stopped.kill(), stopped.wait()))
        stopped.send_signal(signal.SIGSTOP)
        os.waitpid(stopped.pid, os.WUNTRACED)
        pid = {"FAKE_NEW_PID": str(stopped.pid)}
        codes = {name: row["code"] for name, row in CONTRACT["handoff"]["exit"].items()}
        for fake, closed in ((pid, ["w:new"]), (dict(pid, FAKE_REPLACED="behind"), ["w:new"]), ({"FAKE_REPLACED": "lost"}, []),
                             ({"FAKE_REPLACED": "never"}, []),
                             ({"FAKE_REPLACED": "never", "FAKE_LOCKED": "spawn"}, [])):  # no write after the start
            with self.subTest(fake=fake):
                with open(self.env["FAKE_LOG"], "w"):
                    pass
                code, out, closes = run(self.script, self.handoff, self.env, FAKE_ASK_EXIT="124", **fake)
                self.assertEqual((code, [c["close"] for c in closes]),
                                 (codes["record_failed" if "FAKE_LOCKED" in fake else "not_accepted"], closed), out)
                self.assert_work_is_back(out)

    def tagged(self):
        with open(os.path.join(self.env["HERDR_SKILL_STATE_DIR"], "panes", "w_new.json"), encoding="utf-8") as f:
            return "handoff_attempt" in json.load(f)

    @full_edition
    def test_an_unconfirmed_delivery_keeps_the_tag_of_the_new_pane(self):
        code, out, closes = run(self.script, self.handoff, self.env, FAKE_ASK2_EXIT="5", FAKE_ASK2_NOTE="no answer")
        self.assertEqual((code, closes), (CONTRACT["handoff"]["exit"]["delivery_unconfirmed"]["code"], []), out)
        self.assertTrue(self.tagged())

    @full_edition
    def test_a_second_prompt_that_was_sent_and_then_met_a_question_closes_the_calling_pane(self):
        blocked = CONTRACT["ask"]["blocked_line_prefix"] + " the target stopped on a question or an approval."
        code, out, closes = run(self.script, self.handoff, self.env, FAKE_ASK2_EXIT="4", FAKE_ASK2_NOTE=blocked)
        self.assertEqual(code, 0, out)
        self.assertEqual(closes, [{"close": "w:old", "record_present": True}])
        with open(os.path.join(self.env["FAKE_DIR"], "handoffs.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        statuses = [row["status"] for row in rows if row.get("attempt") == rows[0].get("attempt")]
        self.assertEqual(("delivered" in statuses, statuses.count("cleanup")), (True, 1))

    @full_edition
    def test_the_new_coordinator_starts_in_the_folder_of_the_pane_not_in_the_folder_of_the_shell(self):
        # The shell of the caller is in a subfolder of the project.
        project = os.path.join(self.root, "project")
        shell = os.path.join(project, "packages")
        os.makedirs(shell)
        for record_cwd, fake, want in (
                (project, {"FAKE_AGENT_CWD": shell}, project),  # the record of spawn.py wins over `herdr agent get`
                (None, {"FAKE_AGENT_CWD": project}, project),  # an init.py record has no folder: `herdr agent get`
                (None, {}, os.path.realpath(shell))):  # no folder from Herdr, none in the record: os.getcwd()
            with self.subTest(record_cwd=record_cwd, fake=fake):
                write_record(self.env["HERDR_SKILL_STATE_DIR"], record_cwd)  # a done handoff removes the record
                code, out, _ = run(self.script, self.handoff, self.env, cwd=shell, **fake)
                self.assertEqual(code, 0, out)
                with open(self.env["FAKE_LOG"], encoding="utf-8") as f:
                    argv = [e["spawn"] for e in map(json.loads, f) if "spawn" in e][-1]
                self.assertEqual(argv[argv.index("--cwd") + 1], want)

    @full_edition
    def test_a_bad_roles_value_refuses_with_usage_and_starts_no_pane(self):
        # A part that does not reach the new coordinator as written is bad too: a model ID with a colon (its fourth
        # field is no level, or `model:level` is a model ID of the table), a backtick, a space with no model table.
        rows = [{"alias": f"local-{n}", "harness": "pi", "family": "local", "accounts": {"local": {"model": f"gpu/q:{n}"}},
                 "thinking": ["medium", "high"]} for n in ("coding", "medium")]
        table = os.path.join(self.root, ".config", "herdr-skill", "model-table.json")

        def with_table(present):
            if present:
                os.makedirs(os.path.dirname(table), exist_ok=True)
                with open(table, "w", encoding="utf-8") as f:
                    json.dump({"rows": rows}, f)
            elif os.path.exists(table):
                os.remove(table)

        with open(self.handoff, encoding="utf-8") as f:
            before = f.read()
        for value, present in (("worker:codex:astra", False), ("worker:pi:gpu/q:coding", False),
                               ("worker:pi:`quick high`", False), ("worker:pi:quick high", False),
                               ("worker:pi:gpu/q:medium", True)):
            with self.subTest(value=value):
                with_table(present)
                code, out, closes = run(self.script, self.handoff, self.env, "--roles", value)
                self.assertEqual((code, closes, spawn_calls(self.env)),
                                 (CONTRACT["handoff"]["exit"]["usage"]["code"], [], []), out)
                with open(self.handoff, encoding="utf-8") as f:
                    self.assertEqual(f.read(), before)
        # The name of the row passes, with and without a level.
        for value in ("worker:pi:local-medium", "worker:pi:local-coding:high"):
            with self.subTest(value=value):
                with_table(True)
                write_record(self.env["HERDR_SKILL_STATE_DIR"])  # a done handoff removes the record
                code, out, _ = run(self.script, self.handoff, self.env, "--roles", value)
                self.assertEqual(code, 0, out)

    @full_edition
    def test_the_harness_agy_starts_an_agy_coordinator(self):
        code, out, _ = run(self.script, self.handoff, self.env, "--harness", "agy", "--model", "gemini-4-neon-xhigh")
        self.assertEqual(code, 0, out)
        with open(self.env["FAKE_LOG"], encoding="utf-8") as f:
            argv = [e["spawn"] for e in map(json.loads, f) if "spawn" in e][-1]
        options = {name: argv[argv.index(name) + 1] for name in ("--harness", "--role", "--model")}
        self.assertEqual(options, {"--harness": "agy", "--role": "coordinator", "--model": "gemini-4-neon-xhigh"})

    @full_edition
    def test_an_account_reaches_spawn_and_a_bad_account_starts_no_pane(self):
        usage = CONTRACT["handoff"]["exit"]["usage"]["code"]
        for extra in (("--account", "4"), ("--account", "1", "--harness", "pi"), ("--account", "1", "--harness", "agy")):
            with self.subTest(extra=extra):
                code, out, closes = run(self.script, self.handoff, self.env, *extra)
                self.assertEqual((code, closes, spawn_calls(self.env)), (usage, [], []), out)
        with self.subTest(account="2"):
            code, out, _ = run(self.script, self.handoff, self.env, "--account", "2")
            self.assertEqual(code, 0, out)
            argv = spawn_calls(self.env)[-1]
            self.assertEqual(argv[argv.index("--account") + 1], "2")
        with self.subTest(roles="worker:claude2:claude-opus-5-6:xhigh"):
            write_record(self.env["HERDR_SKILL_STATE_DIR"])  # the done handoff above removed the record
            code, out, _ = run(self.script, self.handoff, self.env, "--roles", "worker:claude2:claude-opus-5-6:xhigh")
            self.assertEqual(code, 0, out)
            with open(self.handoff, encoding="utf-8") as f:
                self.assertIn("- worker: `--harness claude --account 2 --model claude-opus-5-6 --thinking xhigh`",
                              f.read())

    @full_edition
    def test_the_roles_section_is_written_one_time_beside_the_open_panes(self):
        sys.path.insert(0, os.path.dirname(self.script))
        self.addCleanup(sys.path.remove, os.path.dirname(self.script))
        import handoff
        role_models = handoff.parse_roles("researcher:claude:claude-sonnet-5-6:high,reviewer:pi:astra:low")
        for _ in range(2):
            with open(self.handoff, encoding="utf-8") as f:
                handoff.append_panes(self.handoff, f.read(), [handoff.pane_line("w:task", "proj-worker-1", "worker",
                                                                                   "working", "/w")], role_models)
        with open(self.handoff, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual((text.count(handoff.ROLES_SECTION), text.count(handoff.SECTION), text.count("w:task")), (1, 1, 1))
        self.assertEqual(text.count("- reviewer: `--harness pi --model astra --thinking low`"), 1)


if __name__ == "__main__":
    unittest.main()

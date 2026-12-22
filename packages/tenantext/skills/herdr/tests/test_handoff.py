"""handoff.py closes the calling coordinator pane after the new pane accepts and the script records the transfer.

The fakes replace `herdr`, spawn.py and ask.py. No Herdr server is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import json
import os
import shutil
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
    out({"agent": {"pane_id": a[2], "agent": "claude", "agent_status": "idle",
                   "cwd": os.environ.get("FAKE_AGENT_CWD")}})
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
    print(json.dumps(record))
'''

# The fake ask.py counts its calls: call 1 is the start prompt, call 2 the second prompt.
FAKE_ASK = '''#!/usr/bin/env python3
import json, os, sys
counter = os.path.join(os.path.dirname(os.environ["FAKE_LOG"]), "ask-calls")
calls = (int(open(counter).read()) if os.path.exists(counter) else 0) + 1
open(counter, "w").write(str(calls))
code = int(os.environ.get("FAKE_ASK_EXIT" if calls == 1 else "FAKE_ASK2_EXIT", "0"))
request = sys.argv[sys.argv.index("--text") + 1].split()[1].rstrip(".")
note = os.environ.get("FAKE_ASK2_NOTE", "")
pin = ["/transcript", 1, "a" * 64]
if calls == 1 and os.environ.get("FAKE_REPLY", "HANDOFF-ACCEPTED").startswith("HANDOFF-ACCEPTED"):
    reason = "accepted"
elif calls == 2 and (not note or note.startswith("BLOCKED:")):
    reason = "question" if code == 4 else "received"
else:
    reason, pin, code = "no turn", None, 5
print(json.dumps(["w:new", request, reason, pin, "/transcript"]))
sys.exit(code)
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
           "FAKE_LOG": os.path.join(root, "log.jsonl"), "FAKE_DIR": session}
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

    @full_edition
    def test_only_the_candidate_closes_before_transfer_and_no_pane_closes_without_delivery(self):
        # A timeout or missing marker on the start prompt closes only the candidate.
        # If a blocked pane prevents the second send, neither pane closes.
        not_sent = CONTRACT["ask"]["not_sent_line_prefix"] + " the target waits on a question or an approval."
        for fake, expected in (({"FAKE_ASK_EXIT": "124"}, 5), ({"FAKE_REPLY": "I read the file."}, 5),
                               ({"FAKE_ASK2_EXIT": "4", "FAKE_ASK2_NOTE": not_sent}, 11)):
            with self.subTest(fake=fake):
                write_record(self.env["HERDR_SKILL_STATE_DIR"])
                with open(self.env["FAKE_LOG"], "w"):
                    pass
                code, out, closes = run(self.script, self.handoff, self.env, **fake)
                self.assertEqual(code, expected, out)
                self.assertEqual([c["close"] for c in closes], ["w:new"] if expected == 5 else [])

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

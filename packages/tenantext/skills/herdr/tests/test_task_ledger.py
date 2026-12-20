"""The task ledger of a space: each finished reply is collected one time, also after a restart, a new session or a
coordinator change; a pane with no authority and a changed terminal get nothing; recovery sends no input.

The fakes: `hc` (and `herdr-core`) serve terminal records from a JSON file and log each call; ask.py answers from a spec
file and moves the terminal through its turn. Both count turns as herdr-core does (status.rs, end_turn): the count rises
by one each time the status leaves working. The real watch.py and _common.py run in a copy of the scripts. No Herdr
server is needed.
Run: python3 -m unittest discover -s skills/herdr/tests
"""
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGY_CARDS = os.path.join(SKILL, "tests", "agy-cards")
SPACE = "sp0test"
with open(os.path.join(SKILL, "contract.json"), encoding="utf-8") as _f:
    _CONTRACT = json.load(_f)
REFUSED = _CONTRACT["watch"]["exit"]["refused"]["code"]
BLOCKED = _CONTRACT["ask"]["blocked_line_prefix"]

# The fake terminals: one JSON file, changed under a lock by the test, the fake hc and the fake ask.py.
WORLD = r'''
import fcntl, json, os


def world(path, change=None):
    """The state of the fake terminals, or the value of change(state) after it changed the state under the lock."""
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        if change is None:
            return state
        out = change(state)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(path + ".tmp", path)
        return out


def set_status(term, state):
    """The turn counter of herdr-core: +1 each time the status leaves working (a turn end or a card)."""
    if (term.get("status") or {}).get("state") == "working" and state != "working":
        term["turn"] = term.get("turn", 0) + 1
    term.setdefault("status", {})["state"] = state
    return term
'''
TOOLS = {}
exec(WORLD, TOOLS)

FAKE_HC = r'''#!/usr/bin/env python3
import sys
''' + WORLD + r'''
args = sys.argv[1:]
with open(os.environ["FAKE_HC_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
path = os.environ["FAKE_HC_STATE"]
verb = args[0] if args else ""
rest = [a for a in args[1:] if not a.startswith("--") and a != "1"]
if verb == "keys":  # the card goes away after a key: blocked to working keeps the turn count
    world(path, lambda s: (set_status(s["terminals"][rest[0]], "working"), s["screens"].update({rest[0]: ""})))
    print("{}")
    sys.exit(0)
state = world(path)
terms = state["terminals"]
if verb == "get":
    if rest and rest[0] in state.get("fail_get", []):  # a lookup that fails: the core gives no record
        sys.exit(1)
    t = terms.get(rest[0] if rest else "")
    if t is None:
        print(json.dumps({"error": {"kind": "not_found"}}))
        sys.exit(3)
    print(json.dumps(t))
elif verb == "ls":
    label = args[args.index("--label") + 1].split("=", 1) if "--label" in args else None
    print(json.dumps({"terminals": [{"address": a, "state": t.get("state")} for a, t in terms.items()
                                    if not label or (t.get("labels") or {}).get(label[0]) == label[1]]}))
elif verb == "read":
    print(state["screens"].get(rest[0] if rest else "", ""))
else:
    print("{}")
'''

# The fake ask.py: the reply, the exit code and an optional gate come from asks/<pane>.json. Like ask.py, a send goes
# only to an idle or done pane; it writes the send receipt (--task) with the turn count that the send saw, and a
# refused send writes none. The receipt comes at once (the send of agy returns at once), or with "late_receipt" when
# the turn ends (`hc send --wait` of Pi and Claude Code returns then). The pane works during the turn; at its end the
# status is done, blocked (exit 4: a card) or still working (exit 124), or the "end" of the spec. A wait-only run on a
# blocked pane ends at once with exit 4.
FAKE_ASK = r'''#!/usr/bin/env python3
import sys, time
''' + WORLD + r'''
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import CONTRACT, ledger_update
args = sys.argv[1:]
pane, path = args[0], os.environ["FAKE_HC_STATE"]
spec = json.load(open(os.path.join(os.environ["FAKE_DIR"], "asks", pane + ".json")))
code = {name: entry["code"] for name, entry in CONTRACT["ask"]["exit"].items()}


def log():
    with open(os.environ["FAKE_ASK_LOG"], "a") as f:
        f.write(json.dumps(args) + "\n")


def typed(state):
    term = state["terminals"][pane]
    now = term["status"]["state"]
    if now in ("working", "blocked"):
        return now
    set_status(term, "working")
    return term["turn"]


def receipt(sent):
    if "--task" not in args:
        return
    key, space = args[args.index("--task") + 1], args[args.index("--space") + 1]

    def change(data):
        task = data["tasks"].get(key)
        if task and task.get("send") == "sending" and (task.get("watcher") or {}).get("pid") == os.getppid():
            task.update(send="sent", sent_turn=sent)
    try:
        ledger_update(space, change)
    except OSError as exc:
        print(f"warning: {exc}", file=sys.stderr)


before = world(path)["terminals"][pane]["status"]["state"]
if "--file" in args:
    sent = world(path, typed)
    if sent in ("working", "blocked"):  # nothing was typed, and there is no receipt
        log()
        print(CONTRACT["ask"]["not_sent_line_prefix"] + " the target works or waits on a question.")
        sys.exit(code["busy"] if sent == "working" else code["blocked"])
    if not spec.get("late_receipt"):
        receipt(sent)
elif before == "blocked":
    log()
    print(CONTRACT["ask"]["blocked_line_prefix"] + " the target stopped on a question.")
    sys.exit(code["blocked"])
log()
end = time.time() + 30
while spec.get("gate") and not os.path.exists(spec["gate"]) and time.time() < end:
    time.sleep(0.05)
if "--file" in args or before == "working":
    after = spec.get("end") or {code["blocked"]: "blocked", code["timeout"]: "working"}.get(spec.get("exit", 0), "done")
    world(path, lambda s: set_status(s["terminals"][pane], after))
if "--file" in args and spec.get("late_receipt"):
    receipt(sent)
print(spec.get("reply", ""))
sys.exit(spec.get("exit", 0))
'''

# Holds the lock of the ledger of a space (argv: scripts folder, space, held file, release file) until the release file exists.
HOLD = r'''import os, sys, time
sys.path.insert(0, sys.argv[1])
from _common import ledger_locked
with ledger_locked(sys.argv[2]):
    open(sys.argv[3], "w").close()
    end = time.time() + 30
    while not os.path.exists(sys.argv[4]) and time.time() < end:
        time.sleep(0.02)
'''


# Like --stop, this probe is a sibling of the watcher. It checks access, not the recorded identity.
WATCHER_VISIBLE = r'''import sys
try:
    with open(f"/proc/{sys.argv[1]}/stat", "rb") as f:
        visible = bool(f.read())
except OSError:
    visible = False
print(visible)
'''


class Ledger(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-ledger-test-")
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        scripts = os.path.join(self.root, "skill", "scripts")
        shutil.copytree(os.path.join(SKILL, "scripts"), scripts, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("contract.json", "roles.json"):
            shutil.copy(os.path.join(SKILL, name), os.path.join(self.root, "skill"))
        with open(os.path.join(scripts, "ask.py"), "w", encoding="utf-8") as f:
            f.write(FAKE_ASK)
        self.watch = os.path.join(scripts, "watch.py")
        bin_dir = os.path.join(self.root, "bin")
        os.makedirs(bin_dir)
        for name in ("hc", "herdr-core"):
            path = os.path.join(bin_dir, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(FAKE_HC)
            os.chmod(path, 0o700)
        os.makedirs(os.path.join(self.root, "asks"))
        self.state_dir = os.path.join(self.root, "state")
        self.hc_state = os.path.join(self.root, "hc.json")
        self.hc_log = os.path.join(self.root, "hc.log")
        self.ask_log = os.path.join(self.root, "ask.log")
        with open(self.hc_state, "w", encoding="utf-8") as f:
            json.dump({"terminals": {}, "screens": {}}, f)
        self.now_ms = int(time.time() * 1000) - 60000
        self.env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": self.root, "HERDR_SKILL_STATE_DIR": self.state_dir,
                    "FAKE_HC_STATE": self.hc_state, "FAKE_HC_LOG": self.hc_log, "FAKE_ASK_LOG": self.ask_log,
                    "FAKE_DIR": self.root, "PYTHONDONTWRITEBYTECODE": "1"}
        self.coordinator("tA")

    # The fake world -------------------------------------------------------------------------------------------
    def edit(self, change):
        """Change the fake terminals under their lock: change(terminals, state)."""
        return TOOLS["world"](self.hc_state, lambda state: change(state["terminals"], state))

    def live(self, address):
        return TOOLS["world"](self.hc_state)["terminals"][address]

    def status(self, address, state):
        """A status change of the agent in the terminal, with the turn counter of herdr-core."""
        self.edit(lambda terms, _: TOOLS["set_status"](terms[address], state))

    def terminal(self, address, role, parent, status="idle", app="claude-code", space=SPACE, created=None):
        self.now_ms += 1000
        term = {"address": address, "state": "live", "created_ms": created or self.now_ms, "parent": parent,
                "pid": os.getpid(), "name": f"proj-{role}-{address}", "turn": 1,
                "labels": {"herdr.space": space, "herdr.tab": "tb1", "skill.role": role},
                "status": {"app": app, "state": status}}
        self.edit(lambda terms, _: terms.update({address: term}))
        return term

    def record(self, address, **fields):
        os.makedirs(os.path.join(self.state_dir, "panes"), exist_ok=True)
        data = dict({"backend": "herdr-core", "pane_id": address, "created_at_epoch": time.time(),
                     "workspace_id": SPACE}, **fields)
        with open(os.path.join(self.state_dir, "panes", f"{address}.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def coordinator(self, address, **record):
        self.terminal(address, "coordinator", None, status="idle", app="pi")
        self.record(address, role="coordinator", session="primary", **record)

    def ask_spec(self, address, reply=None, gate=None, exit_code=0, late_receipt=False):
        with open(os.path.join(self.root, "asks", f"{address}.json"), "w", encoding="utf-8") as f:
            json.dump({"reply": reply or f"reply of {address}", "gate": gate, "exit": exit_code,
                       "late_receipt": late_receipt}, f)

    def task_pane(self, address, role, owner="tA", reply=None, gate=None, exit_code=0, app="claude-code"):
        self.terminal(address, role, owner, app=app)
        self.record(address, role=role, session="subagent", owner_pane_id=owner)
        self.ask_spec(address, reply, gate, exit_code)

    def call(self, me, *args, check=True):
        p = subprocess.run([sys.executable, self.watch, *args], env=dict(self.env, HC_TERMINAL_ID=me),
                           capture_output=True, text=True, timeout=60)
        if check:
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p

    def prompt(self, pane):
        path = os.path.join(self.root, f"prompt-{pane}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"task for {pane}")
        return path

    def register(self, pane, me="tA", result=None, timeout=60):
        p = self.call(me, "--register", "--pane", pane, "--prompt-file", self.prompt(pane), "--timeout", str(timeout),
                      *(["--result", result] if result else []))
        return json.loads(p.stdout.splitlines()[-1])["key"]

    def reg(self, pane, *args, me="tA"):
        """A registration that may be refused: (exit code, the key that it names or None)."""
        p = self.call(me, "--register", "--pane", pane, *args, check=False)
        lines = p.stdout.splitlines()
        return p.returncode, json.loads(lines[-1]).get("key") if lines else None

    def watcher(self, key, me="tA", *extra, start_new_session=False):
        return subprocess.Popen([sys.executable, self.watch, "--task", key, "--space", SPACE, *extra],
                                env=dict(self.env, HC_TERMINAL_ID=me), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=start_new_session)

    def collect(self, me, session="s1", ack=True, delivered=None):
        """One page of --collect, acknowledged unless `ack` is False. "acked" lists the keys that it collected."""
        p = self.call(me, "--collect", "--json", "--session", session, *(["--delivered", delivered] if delivered else []))
        page = dict(json.loads(p.stdout), chars=len(p.stdout), acked=[])
        if ack and page["ack"]:
            page["acked"] = json.loads(self.call(me, "--ack", page["ack"], "--json", "--session", session).stdout)["acked"]
        return page

    def peek(self, me="tA"):
        return json.loads(self.call(me, "--collect", "--peek", "--json").stdout)

    def row(self, key):
        """The ledger row of the task in a peek of its owner, or None."""
        return next((row for rows in self.peek()["groups"].values() for row in rows if row["key"] == key), None)

    @contextlib.contextmanager
    def held_lock(self):
        held, release = os.path.join(self.root, "held"), os.path.join(self.root, "release")
        p = subprocess.Popen([sys.executable, "-c", HOLD, os.path.dirname(self.watch), SPACE, held, release],
                             env=self.env)
        try:
            self.until(lambda: os.path.exists(held), "the held lock")
            yield
        finally:
            open(release, "w").close()
            p.wait(30)

    def asked(self, pane):
        return any(c and c[0] == pane for c in self.calls(self.ask_log))

    def until(self, check, what):
        end = time.time() + 30
        while not check():
            if time.time() > end:
                self.fail(f"timed out: {what}")
            time.sleep(0.05)

    def calls(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def input_calls(self):
        return [c for c in self.calls(self.hc_log) if c and c[0] in ("send", "keys", "type", "interrupt", "kill")]

    # The tests --------------------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def mac_ledger(self):
        import ctypes
        import io
        import struct
        import uuid
        from unittest import mock
        from test_core_layout import _common, load

        watch = load("watch.py")
        real_run = subprocess.run

        def system(args, **kwargs):
            if args == ["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"]:
                return subprocess.CompletedProcess(args, 0, kernel.boot + "\n", "")
            return real_run(args, **kwargs)

        def info(pid, flavor, arg, buf, size):
            # macOS 27.3 proc_bsdinfo: status, PID and start from two processes born in the same second.
            # The kernel gave zero bytes for an unreaped child and after reap.
            if kernel.unreadable:
                return 0
            struct.pack_into("=I", buf, 4, 2)
            struct.pack_into("=I", buf, 12, pid)
            struct.pack_into("=QQ", buf, 120, 1797408256, kernel.usec)
            return 136

        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                watch.ledger_main(list(args))
            return json.loads(out.getvalue())

        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tA"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir), mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(os, "getppid", return_value=11543), mock.patch.object(subprocess, "run", system), \
                mock.patch.object(ctypes, "CDLL") as library:
            library.return_value.proc_pidinfo = info
            kernel = mock.Mock(boot=str(uuid.uuid4()).upper(), usec=703103, unreadable=False)
            yield run, kernel

    def test_mac_collect_protects_a_live_send_but_recovers_the_reply_after_watcher_exit(self):
        import uuid
        from unittest import mock
        from test_core_layout import _common

        with self.mac_ledger() as (run, kernel), mock.patch.object(os, "kill", side_effect=ProcessLookupError):
            for pane, change in (("tW", "pid reuse"), ("tR", "reboot"), ("tS", "exit")):
                self.task_pane(pane, "worker")
                result = os.path.join(self.root, pane + ".txt")
                row = run("--register", "--held", "--pane", pane, "--prompt-file", self.prompt(pane), "--result", result)
                key = row["key"]
                self.assertIn(key, [t["key"] for t in run("--collect", "--json")["groups"]["running"]])
                # The delegate saved its outcome but exited before updating the ledger.
                with open(result, "w") as f:
                    f.write("finished")
                with open(row["files"]["outcome"], "w") as f, mock.patch.object(os, "getpid", return_value=11543):
                    json.dump({"watcher": _common.this_process(), "exit": 0}, f)
                if change == "pid reuse":
                    kernel.usec = 704310
                    # The preview sees PID reuse, but recovery under the lock cannot verify the boot.
                    with mock.patch.object(_common, "boot_id", side_effect=(row["watcher"]["boot"], None)):
                        self.assertFalse(run("--collect", "--json")["collected"])
                elif change == "reboot":
                    kernel.boot = str(uuid.uuid4()).upper()
                else:
                    kernel.unreadable = True
                page = run("--collect", "--json")
                self.assertIn(key, [t["key"] for t in page["collected"]], change)
                self.assertEqual(run("--ack", page["ack"], "--json")["acked"], [key])
                self.assertFalse(run("--collect", "--json")["collected"])

    def test_mac_collect_during_a_failed_identity_read_keeps_the_senders_reply(self):
        from unittest import mock
        from test_core_layout import _common

        with self.mac_ledger() as (run, kernel), mock.patch.object(os, "kill", return_value=None):
            for pane, field, value in (("tW", "boot", ""), ("tR", "unreadable", True)):
                self.task_pane(pane, "worker")
                result = os.path.join(self.root, pane + ".txt")
                row = run("--register", "--held", "--pane", pane, "--prompt-file", self.prompt(pane), "--result", result)
                with mock.patch.object(os, "getpid", return_value=11543):
                    sender = _common.this_process()
                with mock.patch.object(kernel, field, value):
                    run("--collect", "--json")
                with open(result, "w") as f:
                    f.write("finished")
                _common.task_publish(SPACE, row["key"], {"watcher": sender, "exit": 0}, row["files"])
                page = run("--collect", "--json")
                self.assertEqual([item["key"] for item in page["collected"]], [row["key"]])
                run("--ack", page["ack"], "--json")
                self.assertFalse(run("--collect", "--json")["collected"])

    def test_four_roles_are_collected_one_time_across_a_restart_a_new_session_and_a_successor(self):
        gates = {role: os.path.join(self.root, f"gate-{role}") for role in ("reviewer", "scout", "researcher")}
        panes = {"worker": "tW", "reviewer": "tR", "scout": "tS", "researcher": "tQ"}
        for role, pane in panes.items():
            self.task_pane(pane, role, gate=gates.get(role))
        keys = {role: self.register(pane) for role, pane in panes.items()}
        # One key per pane generation before its claim: a second prompt registration names the first task.
        self.assertEqual(self.reg("tW", "--prompt-file", self.prompt("tW"))[1], keys["worker"])
        watchers = {role: self.watcher(key) for role, key in keys.items()}
        for w in watchers.values():
            self.addCleanup(w.kill)
        handoff = os.path.join(self.root, "session", "handoff.md")
        os.makedirs(os.path.dirname(handoff))
        open(handoff, "w").close()
        self.coordinator("tP")  # a coordinator record of the space, but no accepted handoff and a live owner
        replies = []

        def collect(me, session):
            got = self.collect(me, session)
            replies.extend(got["acked"])
            return got

        # A restart of the owner pane (same terminal, same session): the finished worker reply.
        watchers["worker"].wait(30)
        got = collect("tA", "s1")
        self.assertEqual(got["acked"], [keys["worker"]])
        self.assertIn("reply of tW", got["text"])
        # One row per turn: a wait on the collected turn names that task; a pane without authority gets no row.
        self.assertEqual(self.reg("tW", "--wait-only")[1], keys["worker"])
        for peer in ("tP", "tS"):
            self.assertEqual(self.reg("tW", "--wait-only", me=peer)[0], REFUSED)
        listed = {row["key"] for rows in self.peek()["groups"].values() for row in rows if row["key"]}
        self.assertEqual(listed, set(keys.values()))
        # A target that cannot be read now is refused, not a ledger error: the caller runs no ordinary wait on it.
        self.edit(lambda _, state: state.update(fail_get=["tW"]))
        self.assertEqual(self.reg("tW", "--wait-only")[0], REFUSED)
        self.edit(lambda _, state: state.update(fail_get=[]))
        # A new turn works in the pane, still at the count of the collected turn: its wait is a new task, and its
        # reply comes when the turn ends.
        self.status("tW", "working")
        later = self.reg("tW", "--wait-only")[1]
        self.assertNotEqual(later, keys["worker"])
        self.watcher(later, "tA", "--wait-only").wait(30)
        self.assertEqual(self.collect("tA", "s1")["acked"], [later])
        # A new session in the same pane: the reviewer reply.
        open(gates["reviewer"], "w").close()
        watchers["reviewer"].wait(30)
        collect("tA", "s2")
        # A peer without authority reads and collects nothing.
        for name in ("scout", "researcher"):
            open(gates[name], "w").close()
            watchers[name].wait(30)
        asks_before = len(self.calls(self.ask_log))
        peer = collect("tP", "s9")
        self.assertEqual(peer["collected"], [])
        self.assertNotIn("reply of", peer["text"])
        self.assertEqual(len(self.calls(self.ask_log)), asks_before)
        # The accepted successor of the owner collects the rest.
        with open(os.path.join(os.path.dirname(handoff), "handoffs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"old_pane_id": "tA", "new_pane_id": "tB", "status": "recorded"}) + "\n")
        self.terminal("tB", "coordinator", "tA", status="idle", app="pi")
        self.record("tB", role="coordinator", session="primary", owner_pane_id="tA", handoff_file=handoff)
        collect("tB", "s3")
        collect("tB", "s3")
        collect("tA", "s2")
        self.assertEqual(sorted(replies), sorted(keys.values()))
        # The owner has ended: the coordinator record of the space now gives the peer the authority.
        self.edit(lambda terms, _: terms["tA"].update(state="finished"))
        self.assertFalse([row for row in self.collect("tP", "s9")["groups"]["blocked"] if row["key"]])
        self.assertEqual(self.input_calls(), [])

    def test_handoff_rearms_both_delegate_waits_without_another_send_or_a_stale_exit_143(self):
        import shlex
        from unittest import mock
        from test_core_layout import _common, load

        handoff = load("handoff.py")
        path = self.prompt("handoff")
        scripts = os.path.dirname(self.watch)
        with open(os.path.join(scripts, "spawn.py"), "w") as f:
            f.write('import json, os\nprint(json.dumps({"pane_id": os.environ["TARGET"]}))\n')
        results, delegates = {}, []
        for pane, role in (("tW", "worker"), ("tR", "reviewer")):
            self.task_pane(pane, role, exit_code=124)
            results[pane] = os.path.join(self.root, f"result of {pane}.md")
            proc = subprocess.Popen([sys.executable, os.path.join(scripts, "delegate.py"), "--role", role,
                                     "--harness", "pi", "--task", self.prompt(pane), "--result", results[pane]],
                                    env=dict(self.env, HC_TERMINAL_ID="tA", TARGET=pane), stdout=subprocess.DEVNULL)
            delegates.append(proc)
            self.addCleanup(proc.wait, 30)
            self.addCleanup(proc.terminate)
        self.until(lambda: all(self.asked(p) for p in results), "both send receipts")

        def spawn(opts, *args):
            term = self.terminal("tB", "coordinator", "tA", app="pi")
            self.record("tB", role="coordinator", session="primary", harness="pi", name=term["name"], owner_pane_id="tA",
                        handoff_file=path, handoff_attempt=opts["attempt"], created_ms=term["created_ms"])
            return "tB", term["name"], 0

        def set_role(pane, space, old, previous, new):
            self.edit(lambda terms, _: terms[pane]["labels"].update({"skill.role": new}))
            return True

        sent = mock.Mock(return_value=(True, ""))
        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tA"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir), \
                mock.patch.multiple(handoff, agent_process=lambda *_: None, scan_jobs=lambda *_: ("no_jobs", [], ""),
                                    spawn=spawn, ask=lambda *_: (0, "--- reply ---\n" + handoff.MARKER),
                                    set_role=set_role, move_coordinator_links=mock.Mock(),
                                    capture_question=lambda *_: (False, None), send_second=sent, close_previous=mock.Mock()):
            found = _common.detect_backend()
            handoff.transfer(handoff.parse(["--file", path]), found, *handoff.check_caller(found))
            tasks = _common.ledger_read(SPACE)["tasks"]
        with open(os.path.join(self.root, "handoffs.jsonl")) as f:
            waits = json.loads(f.readline())["open_waits"]
        self.assertEqual({w["pane"]: w["result"] for w in waits}, results)
        self.assertEqual({w["key"]: w["deadline"] for w in waits}, {k: t["deadline"] for k, t in tasks.items()})
        flags = {"--task", "--space", "--wait-only", "--handoff"}
        commands = []
        for line in sent.call_args.args[1].splitlines():
            if "watch.py" not in line:
                continue
            cmd = shlex.split(line)
            for index, arg in enumerate(cmd):
                if os.path.basename(arg) == "watch.py" and flags.issubset(cmd):
                    self.assertTrue(os.path.isabs(arg))
                    commands.append(cmd[index + 1:])
        self.assertEqual(len(commands), 2)
        resumes = []
        for args in commands:
            proc = subprocess.Popen([sys.executable, self.watch, *args], env=dict(self.env, HC_TERMINAL_ID="tB"))
            self.addCleanup(proc.wait, 30)
            self.addCleanup(proc.terminate)
            resumes.append(proc)
        for proc in delegates:
            proc.terminate()
            self.assertEqual(proc.wait(30), 143)

        def both_claimed():
            with open(ledger) as f:
                current = json.load(f)["tasks"]
            return all(current[k]["owner"]["address"] == "tB" and current[k]["attempt"] > t["attempt"]
                       for k, t in tasks.items())

        ledger = self.peek("tB")["ledger"]
        self.until(both_claimed, "two successor claims")
        self.assertEqual(self.collect("tB")["groups"]["blocked"], [])
        for pane, result in results.items():
            with open(result, "w") as f:
                f.write(f"Verdict: result from {pane}")
        self.assertEqual([proc.wait(30) for proc in resumes], [0, 0])
        page = self.collect("tB")
        self.assertEqual(set(page["acked"]), set(tasks))
        self.assertEqual(page["groups"]["blocked"], [])
        for pane in results:
            self.assertIn(f"result from {pane}", page["text"])
        self.assertEqual(sorted(c[0] for c in self.calls(self.ask_log)), sorted(results))
        self.assertEqual(self.input_calls(), [])

    def test_gone_panes_keep_uncollected_proof_and_retire_only_empty_rows(self):
        self.task_pane("tW", "worker")
        chat = self.register("tW")
        self.assertEqual(self.watcher(chat).wait(30), 0)
        result = os.path.join(self.root, "result.md")
        self.task_pane("tR", "reviewer", exit_code=124)
        file_key = self.register("tR", result=result, timeout=1)
        self.assertEqual(self.watcher(file_key).wait(30), 124)
        with open(result, "w") as f:
            f.write("Verdict: finished after timeout")
        self.task_pane("tS", "scout", exit_code=124)
        empty = self.register("tS")
        self.assertEqual(self.watcher(empty).wait(30), 124)
        self.task_pane("tU", "researcher")
        uncertain = self.register("tU")
        ledger = self.peek()["ledger"]
        with open(ledger) as f:
            data = json.load(f)
        # The sender ended before it wrote the receipt.
        data["tasks"][uncertain].update(state="sent", send="sending", watcher={"pid": 0})
        with open(ledger, "w") as f:
            json.dump(data, f)
        self.edit(lambda terms, _: [terms.pop(p) for p in ("tW", "tR", "tS", "tU")])
        page = self.collect("tA", ack=False)
        self.assertIn("reply of tW", page["text"])
        self.assertIn("finished after timeout", page["text"])
        self.assertNotIn(empty, {row["key"] for rows in page["groups"].values() for row in rows})
        self.assertIn(empty, page["text"])
        with open(page["ledger"]) as f:
            tasks = json.load(f)["tasks"]
        self.assertEqual(tasks[empty]["state"], "stopped")
        self.assertEqual(tasks[uncertain]["state"], "blocked")
        blocked = {row["key"]: row["line"] for row in page["groups"]["blocked"]}
        self.assertIn(f"watch.py --stop {uncertain}", blocked[uncertain])
        again = self.collect("tA")
        self.assertNotIn(empty, again["text"])
        self.assertEqual(set(again["acked"]), {chat, file_key})
        self.assertEqual(self.collect("tA")["acked"], [])
        self.assertEqual(self.input_calls(), [])

    def test_gone_task_cannot_collect_another_tasks_result_through_a_shared_path(self):
        import io
        from unittest import mock
        from test_core_layout import _common, load

        result = os.path.join(self.root, "result.md")
        alias = os.path.join(self.root, "alias.md")
        os.symlink(result, alias)
        self.task_pane("tW", "worker", exit_code=124)
        gone = self.register("tW", result=alias, timeout=1)
        self.assertEqual(self.watcher(gone).wait(30), 124)
        self.edit(lambda terms, _: terms.pop("tW"))
        self.task_pane("tR", "reviewer")
        other = self.register("tR", result=result)
        with open(result, "w") as f:
            f.write("Verdict: reviewer only")
        self.assertEqual(self.watcher(other).wait(30), 0)
        page = self.collect("tA")
        self.assertEqual(page["acked"], [other])
        self.assertEqual([reply["key"] for reply in page["collected"]], [other])
        for page in (page, self.collect("tA")):
            blocked = {row["key"]: row for row in page["groups"]["blocked"]}
            self.assertEqual(blocked[gone]["state"], "blocked")

        # Closing the collected writer cannot give its proof to the earlier task.
        self.edit(lambda terms, _: terms.pop("tR"))
        page = self.collect("tA")
        self.assertNotIn(gone, page["acked"])
        self.assertIn(gone, {row["key"] for row in page["groups"]["blocked"]})

        # A watcher already published this reply. Closing its pane must not hide it behind the other open row.
        published = os.path.join(self.root, "published.md")
        self.task_pane("tS", "scout")
        self.register("tS", result=published)
        self.task_pane("tP", "worker")
        writer = self.register("tP", result=published)
        with open(published, "w") as f:
            f.write("Verdict: published before close")
        self.assertEqual(self.watcher(writer).wait(30), 0)
        self.assertEqual(self.row(writer)["state"], "ready")
        self.edit(lambda terms, _: terms.pop("tP"))
        page = self.collect("tA")
        self.assertEqual(page["acked"], [writer])
        self.assertIn("published before close", page["text"])

        # A stopped attempt whose pane is gone cannot write the late result of a retry.
        retry_path = os.path.join(self.root, "retry.md")
        self.task_pane("tF", "worker", exit_code=124)
        first = self.register("tF", result=retry_path, timeout=1)
        self.assertEqual(self.watcher(first).wait(30), 124)
        self.call("tA", "--stop", first)
        self.edit(lambda terms, _: terms.pop("tF"))
        self.task_pane("tN", "worker", exit_code=124)
        retry = self.register("tN", result=retry_path, timeout=1)
        self.assertEqual(self.watcher(retry).wait(30), 124)
        with open(retry_path, "w") as f:
            f.write("Verdict: late retry")
        self.edit(lambda terms, _: terms.pop("tN"))
        page = self.collect("tA")
        self.assertEqual(page["acked"], [retry])
        proofs = {reply["key"]: reply["proof"] for reply in page["collected"]}
        self.assertEqual(proofs[retry], retry_path)
        self.assertIn("late retry", page["text"])

        # Stopping the wait does not close the pane. It can write after the retry registers.
        shared = os.path.join(self.root, "shared.md")
        self.task_pane("tOld", "worker", exit_code=124)
        old = self.register("tOld", result=shared, timeout=1)
        self.assertEqual(self.watcher(old).wait(30), 124)
        self.call("tA", "--stop", old)
        self.task_pane("tNew", "worker", exit_code=124)
        new = self.register("tNew", result=shared, timeout=1)
        self.assertEqual(self.watcher(new).wait(30), 124)
        with open(shared, "w") as f:
            f.write("Verdict: late reply from the stopped task")
        self.edit(lambda terms, _: terms.pop("tOld"))
        self.edit(lambda terms, _: terms.pop("tNew"))
        page = self.collect("tA")
        self.assertNotIn(new, page["acked"])
        self.assertIn(new, {row["key"] for row in page["groups"]["blocked"]})

        # Register a retry while the lookup of the stopped pane changes the file or the ledger.
        watch = load("watch.py")
        path = os.path.join(self.root, "prior.md")
        self.task_pane("tPrior", "worker")
        prior = self.register("tPrior", result=path)
        self.call("tA", "--stop", prior)
        self.edit(lambda terms, _: terms.pop("tPrior"))
        self.task_pane("tRetry", "worker")

        def register_retry(result, during_lookup):
            def get(pane):
                if pane == "tPrior":
                    during_lookup()
                return _common.core_get(pane)

            with mock.patch.object(watch, "core_get", get), contextlib.redirect_stdout(io.StringIO()) as out:
                watch.register(["--register", "--pane", "tRetry", "--wait-only", "--result", result])
                return json.loads(out.getvalue())["key"]

        def write_reply():
            with open(path, "w") as f:
                f.write("Verdict: previous task")

        def change_row():
            watch.ledger_update(SPACE, lambda data: data["tasks"][prior].update(pane="tOther"))

        def expect_refusal(target):
            before = watch.ledger_read(SPACE)["tasks"]
            with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as refused:
                register_retry(target, write_reply)
            self.assertEqual(refused.exception.code, _CONTRACT["watch"]["exit"]["usage"]["code"])
            self.assertIn(target, err.getvalue())
            self.assertEqual(watch.ledger_read(SPACE)["tasks"], before)

        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tA"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir):
            # A regular file as the parent gives NotADirectoryError even for root.
            expect_refusal(os.path.join(shared, "result.md"))
            expect_refusal(path)  # The stopped pane wrote its reply during the lookup.

            # A new pane on the old row has no proof that it ended before registration.
            os.remove(path)
            key = register_retry(path, change_row)
            tasks = watch.ledger_read(SPACE)["tasks"]
            self.assertEqual(tasks[prior]["pane"], "tOther")
            self.assertNotIn(prior, tasks[key]["ended_at_registration"])

    def test_mixed_and_new_journal_chains_authorize_collect_and_handoff(self):
        from test_core_layout import _common

        mine = self.terminal("tD", "coordinator", "tC", app="pi")
        path = self.prompt("handoff")
        self.record("tD", role="coordinator", owner_pane_id="tC", handoff_file=path, created_ms=mine["created_ms"])
        for pane, legacy in (("tW", False), ("tX", True)):
            with self.subTest(legacy=legacy):
                self.task_pane(pane, "worker")
                code, key = self.reg(pane, "--wait-only")
                self.assertEqual(code, 0)
                with open(self.peek()["ledger"]) as f:
                    task = json.load(f)["tasks"][key]
                with open(os.path.join(self.root, "handoffs.jsonl"), "w") as f:
                    for old, new, start, end in (("tA", "tB", task["owner"]["created_ms"], 200),
                                                 ("tB", "tC", 200, 300), ("tC", "tD", 300, mine["created_ms"])):
                        edge = dict(status="recorded", old_pane_id=old, new_pane_id=new)
                        if not legacy or new == "tD":
                            edge.update(old_created_ms=start, new_created_ms=end, space=SPACE,
                                        open_waits=[_common.wait_snapshot(task)])
                        f.write(json.dumps(edge) + "\n")
                # tA stays live, so the owner-ended fallback cannot authorize either operation.
                running = self.collect("tD")["groups"]["running"]
                self.assertIn(key, [row["key"] for row in running if row["authority"]])
                self.assertEqual(self.watcher(key, "tD", "--wait-only", "--handoff").wait(30), 0)
                self.assertEqual(self.collect("tD")["acked"], [key])

    def test_a_changed_live_terminal_gives_no_read_and_no_input(self):
        # The disk record stays as it was: only the live terminal changes.
        changes = {"generation": ("created_ms", 1), "parent": ("parent", "tX"),
                   "space": ("labels", {"herdr.space": "sp0other", "herdr.tab": "tb1", "skill.role": "worker"}),
                   "role label": ("labels", {"herdr.space": SPACE, "herdr.tab": "tb1", "skill.role": "reviewer"}),
                   "later turn": ("turn", 8)}
        for name, (field, value) in changes.items():
            with self.subTest(change=name):
                pane = f"t{name[:3]}"
                self.task_pane(pane, "worker")
                key = self.register(pane)
                self.watcher(key).wait(30)
                saved = self.live(pane)[field]
                self.edit(lambda terms, _: terms[pane].update({field: value}))
                asks, reads = len(self.calls(self.ask_log)), len(self.calls(self.hc_log))
                got = self.collect("tA")
                self.assertEqual(got["collected"], [])
                self.assertNotIn(f"reply of {pane}", got["text"])
                self.assertIn(key, [row["key"] for row in got["groups"]["blocked"]])
                self.assertEqual(len(self.calls(self.ask_log)), asks)
                self.assertFalse([c for c in self.calls(self.hc_log)[reads:] if c and c[0] == "read"])
                # The blocked check took nothing: with the terminal true again, the reply comes one time.
                self.edit(lambda terms, _: terms[pane].update({field: saved}))
                self.assertEqual(self.collect("tA")["acked"], [key])
        with self.subTest(change="during the wait"):
            gate = os.path.join(self.root, "gate-during")
            self.task_pane("tDw", "worker", gate=gate)
            key = self.register("tDw")
            w = self.watcher(key)
            self.until(lambda: self.asked("tDw"), "the send")
            self.edit(lambda terms, _: terms["tDw"]["labels"].update({"skill.role": "reviewer"}))
            open(gate, "w").close()
            w.wait(30)
            # The watcher took nothing: the reply does not come later, also with the terminal true again.
            self.edit(lambda terms, _: terms["tDw"]["labels"].update({"skill.role": "worker"}))
            got = self.collect("tA")
            self.assertEqual(got["acked"], [])
            self.assertNotIn("reply of tDw", got["text"])
        self.assertEqual(self.input_calls(), [])

    def permission_card(self):
        with open(os.path.join(AGY_CARDS, "command.txt"), encoding="utf-8") as f:
            card = f.read()
        self.task_pane("tG", "worker", app="antigravity")
        folder = os.path.join(self.state_dir, "auto-approve", "spaces")
        os.makedirs(folder)
        with open(os.path.join(folder, f"core+{SPACE}.json"), "w", encoding="utf-8") as f:
            json.dump({"backend": "core", "space": SPACE, "on": True}, f)

        def show_card():
            def change(terms, state):
                TOOLS["set_status"](terms["tG"], "blocked")["status"]["kind"] = "permission"
                state["screens"]["tG"] = card
            self.edit(change)
        return show_card

    @unittest.skipUnless(os.path.isdir(AGY_CARDS), "this edition does not include the agy permission cards")
    def test_a_permission_card_after_a_stop_gets_no_key(self):
        from test_core_layout import load

        show_card = self.permission_card()
        gate = os.path.join(self.root, "gate")
        self.ask_spec("tG", reply=f"{BLOCKED} a card", gate=gate, exit_code=4)
        key = self.register("tG", result=os.path.join(self.root, "RESULT.md"), timeout=10)
        with self.watcher(key) as watcher:
            self.until(lambda: self.asked("tG"), "the send")
            with self.mac_ledger(), contextlib.redirect_stdout(None):  # stop without a signal on either host
                load("watch.py").stop(["--stop", key])
            show_card()
            open(gate, "w").close()
            code = watcher.wait(30)
        self.assertEqual(self.input_calls(), [])
        self.assertEqual(code, _CONTRACT["watch"]["exit"]["blocked"]["code"])

    @unittest.skipUnless(os.path.isdir(AGY_CARDS), "this edition does not include the agy permission cards")
    def test_recovery_with_a_permission_card_and_auto_approval_on_sends_no_key(self):
        show_card = self.permission_card()
        result = os.path.join(self.root, "RESULT.md")
        # Control: the plain wait of the normal path answers this card, so the fixture is one that gets a key.
        show_card()
        self.call("tA", "--pane", "tG", "--file", result, "--timeout", "1", "--blocked", check=False)
        self.assertTrue(self.input_calls())
        os.remove(self.hc_log)
        # Recovery: the watcher of an earlier session timed out; then the pane stops on the card. A collect and a
        # wait-only watcher follow.
        with open(result, "w", encoding="utf-8") as f:
            f.write("an old verdict\n")  # a wait on it would end at once: no task is recorded
        self.assertNotEqual(self.reg("tG", "--prompt-file", self.prompt("tG"), "--result", result)[0], 0)
        os.remove(result)
        self.status("tG", "idle")
        self.ask_spec("tG", exit_code=124)  # the send is delivered and the pane still works at the deadline
        key = self.register("tG", result=result, timeout=2)
        self.watcher(key).wait(30)
        show_card()
        os.remove(self.hc_log)
        self.collect("tA", "s2")
        self.assertEqual(self.reg("tG", "--wait-only")[1], key)
        self.watcher(key, "tA", "--wait-only", "--timeout", "2").wait(30)
        self.assertEqual(self.input_calls(), [])

    def test_two_claimers_one_collection_a_stop_that_stays_and_a_failed_write_that_keeps_the_reply(self):
        with self.subTest("two claimers"):
            self.task_pane("tC", "scout")
            key = self.register("tC")
            self.watcher(key).wait(30)
            page = self.collect("tA", ack=False)  # shown, but the caller did not acknowledge it yet
            with self.held_lock():
                acks = [subprocess.Popen([sys.executable, self.watch, "--ack", page["ack"], "--json"],
                                         env=dict(self.env, HC_TERMINAL_ID="tA"), stdout=subprocess.PIPE, text=True)
                        for _ in range(2)]
                time.sleep(2)
            got =[json.loads(p.communicate(timeout=60)[0]) for p in acks]
            self.assertEqual(sum(len(g["acked"]) for g in got), 1)
        with self.subTest("page"):
            keys = []
            for i in range(5):  # each reply escapes to about 30,000 characters of JSON: one page holds one in full
                pane = f"tL{i}"
                self.task_pane(pane, "worker", reply="é" * 5000)
                keys.append(self.register(pane))
                self.watcher(keys[-1]).wait(30)
            self.task_pane("tLv", "reviewer")  # a result file with a verdict line of 12,000 escaped characters
            result = os.path.join(self.root, "RESULT-long.md")
            keys.append(self.register("tLv", result=result))
            with open(result, "w", encoding="utf-8") as f:
                f.write("Verdict: " + "é" * 12000 + "\n")
            self.watcher(keys[-1]).wait(30)
            first = self.collect("tA", ack=False)  # an interrupted delivery: the caller never got this page
            self.assertLess(first["chars"], 65536)
            self.assertTrue(first["remaining"])
            got = []
            for _ in range(10):
                page = self.collect("tA")
                self.assertLess(page["chars"], 65536)
                got += page["acked"]
                if not page["collected"]:
                    break
            self.assertEqual(sorted(got), sorted(keys))
        with self.subTest("stop"):  # a stop while the send waits, before its receipt; then the turn ends in the pane
            gate = os.path.join(self.root, "gate-stop")
            self.task_pane("tT", "worker")
            self.ask_spec("tT", gate=gate, late_receipt=True)
            key = self.register("tT")
            w = self.watcher(key, start_new_session=True)
            try:
                self.until(lambda: self.asked("tT"), "the send")
                can_signal = sys.platform == "linux" and subprocess.check_output(
                    [sys.executable, "-c", WATCHER_VISIBLE, str(w.pid)], env=self.env, timeout=5) == b"True\n"
                self.call("tA", "--stop", key)
                # If the watcher is not visible, let its late reply reach the stopped task.
                open(gate, "w").close()
                self.assertEqual(w.wait(30), -signal.SIGTERM if can_signal else 0)
            finally:
                if w.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(w.pid, signal.SIGKILL)
                    w.wait(5)
            if can_signal:
                self.status("tT", "done")  # the pane finishes even though the watcher and fake ask.py ended
            codes = _CONTRACT["watch"]["exit"]
            self.assertEqual(self.watcher(key, "tA", "--wait-only").wait(30), codes["usage"]["code"])
            self.assertEqual(self.reg("tT", "--wait-only"), (codes["watched"]["code"], key))
            self.assertEqual(self.collect("tA")["collected"], [])
        with self.subTest("re-arm"):
            self.task_pane("tO", "worker", exit_code=124)
            key = self.register("tO", timeout=1)
            self.watcher(key).wait(30)
            timed_out = self.row(key)["outcome"]
            self.ask_spec("tO")
            self.assertEqual(self.reg("tO", "--wait-only", "--timeout", "120")[1], key)
            self.watcher(key, "tA", "--wait-only").wait(30)
            waits = [c for c in self.calls(self.ask_log) if c[0] == "tO" and "--wait-only" in c]
            self.assertGreater(int(waits[-1][waits[-1].index("--timeout") + 1]), 60)  # the new timeout holds
            # The timeout notice reached the session; it does not stand for the later reply.
            got = self.collect("tA", delivered=f"{key}:{timed_out}")
            self.assertEqual(got["acked"], [key])
            self.assertIn("reply of tO", got["text"])
        with self.subTest("card"):  # a card in the task turn keeps the task: the work after the approval is its reply
            self.task_pane("tK", "worker", exit_code=4, reply="a question")
            key = self.register("tK")
            self.watcher(key).wait(30)
            self.status("tK", "working")  # the owner approved the card
            self.ask_spec("tK", reply="the work after the card")
            self.assertEqual(self.reg("tK", "--wait-only")[1], key)
            self.watcher(key, "tA", "--wait-only").wait(30)
            got = self.collect("tA")
            self.assertEqual(got["acked"], [key])
            self.assertIn("the work after the card", got["text"])
        with self.subTest("card, then the end before the re-arm"):  # the result file comes under the task key
            def card_task(pane):
                self.task_pane(pane, "reviewer", exit_code=4, reply=f"{BLOCKED} a card")
                result = os.path.join(self.root, f"RESULT-{pane}.md")
                key = self.register(pane, result=result)
                self.watcher(key).wait(30)
                self.status(pane, "working")  # the owner approved the card
                self.status(pane, "done")  # the work after the card ended and wrote the file
                with open(result, "w", encoding="utf-8") as f:
                    f.write(f"Verdict: file-of-{pane}\n")
                self.ask_spec(pane, reply="the chat after the card")
                return key
            key = card_task("tKf")
            self.assertEqual(self.reg("tKf", "--wait-only")[1], key)
            self.watcher(key, "tA", "--wait-only").wait(30)
            got = self.collect("tA")
            self.assertEqual(got["acked"], [key])
            self.assertIn("file-of-tKf", got["text"])
            self.assertEqual(self.collect("tA")["acked"], [])
            # A later turn after that work: the registration blocks the task, and a wait on its key reads nothing.
            key = card_task("tKl")
            self.status("tKl", "working")
            self.status("tKl", "done")
            self.assertNotEqual(self.reg("tKl", "--wait-only")[1], key)
            self.assertNotEqual(self.watcher(key, "tA", "--wait-only").wait(30), 0)
            self.assertNotIn(key, self.collect("tA")["acked"])
            # The count cannot tell that later turn from one more approval of the task: no wait reads chat in place
            # of the file task, and the ledger names its result file.
            self.assertEqual(self.reg("tKl", "--wait-only")[0], REFUSED)
            got = self.collect("tA")
            self.assertNotIn("the chat after the card", got["text"])
            self.assertIn(os.path.join(self.root, "RESULT-tKl.md"),
                          next(row["line"] for row in got["groups"]["blocked"] if row["key"] == key))
            # A second card in the work after the first, and a wait that starts while it shows: the task keeps its
            # key and its file through both approvals.
            self.task_pane("tKs", "reviewer", exit_code=4, reply=f"{BLOCKED} a card")
            result = os.path.join(self.root, "RESULT-tKs.md")
            key = self.register("tKs", result=result)
            self.watcher(key).wait(30)
            self.status("tKs", "working")  # the owner approved the card
            self.status("tKs", "blocked")  # the work stopped on a second card
            self.assertEqual(self.reg("tKs", "--wait-only")[1], key)
            self.watcher(key, "tA", "--wait-only").wait(30)
            self.status("tKs", "working")  # the owner approved the second card
            self.status("tKs", "done")
            with open(result, "w", encoding="utf-8") as f:
                f.write("Verdict: file-of-tKs\n")
            self.assertEqual(self.reg("tKs", "--wait-only")[1], key)
            self.watcher(key, "tA", "--wait-only").wait(30)
            got = self.collect("tA")
            self.assertEqual(got["acked"], [key])
            self.assertIn("file-of-tKs", got["text"])
            self.assertEqual(self.collect("tA")["acked"], [])
        with self.subTest("refused send"):  # a card before the send: nothing was typed, then a send under a new key
            self.task_pane("tN", "worker")
            self.status("tN", "blocked")
            key = self.register("tN")
            self.watcher(key).wait(30)
            self.status("tN", "idle")
            self.assertNotEqual(self.watcher(key, "tA", "--wait-only").wait(30), 0)  # no wait for an unsent task
            later = self.register("tN")
            self.watcher(later).wait(30)
            self.assertEqual(self.collect("tA")["acked"], [later])
            self.assertIsNone(self.row(key))  # the new send retired the unsent task: no open row asks for a decision
            self.assertNotEqual(self.watcher(key, "tA", "--wait-only").wait(30), 0)
            self.assertEqual(self.collect("tA")["acked"], [])
        with self.subTest("file after a notice"):  # the notice named the result file only: the file comes on a page
            self.task_pane("tV", "reviewer")
            result = os.path.join(self.root, "RESULT-tV.md")
            key = self.register("tV", result=result)
            with open(result, "w", encoding="utf-8") as f:
                f.write("Verdict: tested\n")
            self.watcher(key).wait(30)
            got = self.collect("tA", delivered=f"{key}:{self.row(key)['outcome']}")
            self.assertEqual(got["acked"], [key])
            self.assertIn("tested", got["text"])
            self.assertEqual(self.collect("tA")["acked"], [])
        with self.subTest("failed write"):
            gate = os.path.join(self.root, "gate-write")
            self.task_pane("tF", "reviewer", gate=gate)
            key = self.register("tF")
            w = self.watcher(key)
            self.until(lambda: self.asked("tF"), "the send")
            ledger = self.peek()["ledger"]
            # Even root cannot unlink a directory at the temporary path that write_private uses for the ledger.
            os.mkdir(f"{ledger}.{w.pid}.tmp")
            open(gate, "w").close()
            self.assertEqual(w.wait(30), 0)
            with open(ledger, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["tasks"][key]["state"], "sent")
            # A re-arm takes the stored outcome first: the reply stays, ready for a collect.
            self.assertEqual(self.reg("tF", "--wait-only")[1], key)
            got = self.collect("tA")
            self.assertEqual(got["acked"], [key])
            self.assertIn("reply of tF", got["text"])


if __name__ == "__main__":
    unittest.main()

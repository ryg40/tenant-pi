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

from caught_stderr import catch_stderr  # noqa: E402

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGY_CARDS = os.path.join(SKILL, "tests", "agy-cards")
SPACE = "sp0test"
with open(os.path.join(SKILL, "contract.json"), encoding="utf-8") as _f:
    _CONTRACT = json.load(_f)
REFUSED = _CONTRACT["watch"]["exit"]["refused"]["code"]
WATCHED = _CONTRACT["watch"]["exit"]["watched"]["code"]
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

# The line that `hc read` itself adds to its plain output for a blocked pane.
HC_NOTE = "\n[hc] only its screen: it is blocked; history is not scrolled in this state"

FAKE_HC = r'''#!/usr/bin/env python3
import sys
''' + WORLD + f"\nHC_NOTE = {HC_NOTE!r}\n" + r'''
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
    text = state["screens"].get(rest[0] if rest else "", "")
    status = ((terms.get(rest[0] if rest else "") or {}).get("status") or {}).get("state")
    if "--json" in args:
        print(json.dumps({"text": text, "complete": status != "blocked", "how": "screen"}))
    else:  # The plain output of the real hc ends with a line of hc itself.
        print(text + (HC_NOTE if status == "blocked" else ""))
elif verb == "send":  # The real ask.py waits until the test ends the turn.
    turn = world(path, lambda s: set_status(s["terminals"][args[-2]], "working")["turn"])
    print(json.dumps({"started": True, "turn": turn}))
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

# A watch.py in place of the copy: its first run is the real watch.py (watch_real.py), each later run fails for another
# cause than a refusal: exit 2 (a ledger error), or with RETRY_END=signal a SIGKILL.
RETRY_WATCH = r'''import os, signal, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "watch.runs"), "a") as f:
    f.write("x")
if os.path.getsize(os.path.join(here, "watch.runs")) == 1:
    os.execv(sys.executable, [sys.executable, os.path.join(here, "watch_real.py"), *sys.argv[1:]])
if os.environ.get("RETRY_END") == "signal":
    os.kill(os.getpid(), signal.SIGKILL)
sys.exit(2)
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
        held, release = (os.path.join(tempfile.mkdtemp(dir=self.root), name) for name in ("held", "release"))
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
        end = time.time() + 60  # only stops a hang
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

    def test_a_stalled_then_failed_record_write_does_not_block_the_send_or_the_result(self):
        result = os.path.join(self.root, "result")
        self.task_pane("tW", "worker", gate=result)
        key = self.register("tW", result=result, timeout=15)
        # Fail only the record open in the child process. The send must run while that open is still pending.
        with open(os.path.join(self.root, "sitecustomize.py"), "w", encoding="utf-8") as f:
            f.write(r'''
import os, sys, time

folder = os.path.join(os.environ["HERDR_SKILL_STATE_DIR"], "watches", "tA+")

def fail_record(event, args):
    if (event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR)
            and isinstance(args[0], (str, bytes)) and os.path.dirname(os.fsdecode(args[0])) == folder):
        end = time.monotonic() + 5
        while not os.path.exists(os.environ["FAKE_ASK_LOG"]) and time.monotonic() < end:
            time.sleep(0.02)
        with open(os.path.join(os.environ["FAKE_DIR"], "result"), "w") as f:
            f.write("sent" if os.path.exists(os.environ["FAKE_ASK_LOG"]) else "blocked")
        raise RuntimeError("watch record failed")

sys.addaudithook(fail_record)
''')
        self.env["PYTHONPATH"] = self.root
        watcher = self.call("tA", "--task", key, "--space", SPACE)
        self.assertEqual(watcher.stderr, "")
        args, = self.calls(self.ask_log)
        self.assertIn("--file", args)
        with open(result) as f:
            self.assertEqual(f.read(), "sent")
        self.assertEqual(self.row(key)["state"], "ready")

    def test_file_wait_keeps_one_record_after_the_send_and_during_handoff(self):
        from test_core_layout import _common

        shutil.copy(os.path.join(SKILL, "scripts", "ask.py"), os.path.dirname(self.watch))
        self.task_pane("tW", "worker")
        self.edit(lambda terms, _: terms["tW"].update(name="proj-worker-1"))
        result = os.path.join(self.root, "result")
        key = self.register("tW", result=result)
        owner = self.watcher(key)
        self.addCleanup(owner.wait, 30)
        self.addCleanup(owner.terminate)
        self.until(lambda: any(c[0] == "wait" for c in self.calls(self.hc_log)), "ask.py waits on the send")
        folder = os.path.join(self.state_dir, "watches", "tA+")
        self.until(lambda: os.path.isfile(os.path.join(folder, f"{owner.pid}.json")), "the owner's watch record")
        during_send = os.listdir(folder)
        self.status("tW", "done")
        with open(self.peek()["ledger"]) as f:
            task = json.load(f)["tasks"][key]
        self.until(lambda: os.path.getsize(task["files"]["stdout"]), "the send ends before the file is ready")
        self.assertEqual(during_send, [f"{owner.pid}.json"])
        term = self.terminal("tB", "coordinator", "tA", app="pi")
        self.record("tB", role="coordinator", owner_pane_id="tA", handoff_file=self.prompt("handoff"),
                    created_ms=term["created_ms"])
        with open(os.path.join(self.root, "handoffs.jsonl"), "w") as f:
            edge = dict(status="recorded", old_pane_id="tA", new_pane_id="tB", space=SPACE,
                        old_created_ms=task["owner"]["created_ms"], new_created_ms=term["created_ms"],
                        open_waits=[_common.wait_snapshot(task)])
            f.write(json.dumps(edge) + "\n")
        successor = self.watcher(key, "tB", "--wait-only", "--handoff")
        self.addCleanup(successor.wait, 30)
        self.addCleanup(successor.terminate)
        folders = []
        for caller, watcher in (("tA", owner), ("tB", successor)):
            folder = os.path.join(self.state_dir, "watches", caller + "+")
            folders.append(folder)
            name = f"{watcher.pid}.json"
            path = os.path.join(folder, name)
            self.until(lambda: os.path.isfile(path) or watcher.poll() is not None, "the watch record")
            self.assertEqual(os.listdir(folder), [name])
            with open(path) as f:
                record = json.load(f)
            self.assertEqual((record["target"], record["name"]), ("tW", "proj/worker1"))
        # Wait until a second follower actually finds the first follower's lock held.
        with open(os.path.join(self.root, "sitecustomize.py"), "w", encoding="utf-8") as f:
            f.write(r'''
import fcntl, os

flock = fcntl.flock

def observe_lock(*args):
    try:
        return flock(*args)
    except BlockingIOError:
        open(os.path.join(os.environ["FAKE_DIR"], "contended"), "w").close()
        raise

fcntl.flock = observe_lock
''')
        self.env["PYTHONPATH"] = self.root
        second = self.watcher(key, "tB", "--wait-only", "--handoff")
        try:
            self.until(lambda: os.path.exists(os.path.join(self.root, "contended")), "the second follower's lock conflict")
            self.assertEqual(os.listdir(folders[1]), [f"{successor.pid}.json"])
        finally:
            second.terminate()
            second.wait(30)
        with open(result, "w") as f:
            f.write("done")
        for watcher, folder in zip((owner, successor), folders):
            self.assertEqual(watcher.wait(30), 0)
            self.assertEqual(os.listdir(folder), [])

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
        # An owner with no role gets the wait data of its own task, and none of a task of another terminal.
        self.terminal("tU", None, None, app="pi")
        self.task_pane("tX", "worker", owner="tU")
        own = self.register("tX", me="tU")
        rows = [row for rows in self.peek("tU")["groups"].values() for row in rows if row["key"]]
        self.assertEqual({row["key"] for row in rows if "attempt" in row}, {own})
        self.call("tU", "--stop", own)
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

    @unittest.skipUnless(sys.platform == "linux" and os.path.exists("/bin/bash"), "uses Linux /proc and bash")
    def test_a_handoff_wait_in_the_background_form_of_pi_outlives_its_shell(self):
        """The first check of a wait can be slow (hc get). The shell of the form ends only after the first line of the
        wait; the wait then lives on below process 1. It takes over when the old watcher ends: its claim reads the
        caller again by its address, not by its chain of parents, and no false end comes."""
        import shlex
        from pathlib import Path
        from test_core_layout import _common

        hc = os.path.join(self.root, "bin", "hc")
        with open(hc, encoding="utf-8") as f:
            text = f.read()
        with open(hc, "w", encoding="utf-8") as f:
            f.write(text.replace("\n", '\nimport os, time; time.sleep(float(os.environ.get("FAKE_HC_DELAY", "0")))\n', 1))
        self.task_pane("tW", "worker")
        result = os.path.join(self.root, "result")
        key = self.register("tW", result=result)
        owner = self.watcher(key)
        self.addCleanup(owner.wait, 30)
        self.addCleanup(owner.kill)
        self.until(lambda: self.asked("tW"), "the send")
        self.status("tW", "done")
        with open(self.peek()["ledger"]) as f:
            task = json.load(f)["tasks"][key]
        self.until(lambda: os.path.getsize(task["files"]["stdout"]), "the send ends before the file is ready")
        term = self.terminal("tB", "coordinator", "tA", app="pi")
        self.record("tB", role="coordinator", owner_pane_id="tA", handoff_file=self.prompt("handoff"),
                    created_ms=term["created_ms"])
        with open(os.path.join(self.root, "handoffs.jsonl"), "w") as f:
            f.write(json.dumps(dict(status="recorded", old_pane_id="tA", new_pane_id="tB", space=SPACE,
                                    old_created_ms=task["owner"]["created_ms"], new_created_ms=term["created_ms"],
                                    open_waits=[_common.wait_snapshot(task)])) + "\n")
        log = os.path.join(self.root, "wait.log")
        command = shlex.join([sys.executable, self.watch, "--task", key, "--space", SPACE, "--wait-only", "--handoff"])
        form = (f"nohup {command} > {shlex.quote(log)} 2>&1 </dev/null & "
                f"for i in $(seq 50); do [ -s {shlex.quote(log)} ] && break; sleep 0.2; done")
        shell = subprocess.Popen(["/bin/bash", "-c", form], env=dict(self.env, HC_TERMINAL_ID="tB", FAKE_HC_DELAY="1.5"),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual(shell.wait(30), 0)
        self.assertTrue(os.path.getsize(log), "the shell ended before the first line of the wait")
        owner.kill()  # the old watcher ends after the shell: the wait claims below process 1
        owner.wait(30)
        def claimed():
            with open(self.peek()["ledger"]) as f:
                watcher = json.load(f)["tasks"][key].get("watcher") or {}
            return watcher.get("pid") not in (None, owner.pid) or "error" in Path(log).read_text()
        self.until(claimed, "the claim of the wait")
        with open(result, "w") as f:
            f.write("done")
        self.until(lambda: self.row(key)["state"] == "ready" or "error" in Path(log).read_text(), "the outcome")
        self.assertEqual(self.row(key)["state"], "ready", Path(log).read_text())

    @unittest.skipUnless(sys.platform == "linux" and os.path.exists("/bin/bash"), "uses Linux /proc and bash")
    def test_wrapped_ledger_waits_do_not_hide_other_jobs(self):
        # The background shell of Claude Code: its own session, /dev/null in, a log file out, and one end of a socket
        # pair of the agent (this process) on descriptor 10. Only the work beside the wait is a job, and it goes on.
        import shlex
        import socket
        import threading
        from pathlib import Path
        from unittest import mock
        from test_core_layout import _common, load

        handoff = load("handoff.py")
        root, scripts = Path(self.root), Path(self.watch).parent
        (scripts / "spawn.py").write_text('import json, os\nprint(json.dumps({"pane_id": os.environ["TARGET"]}))\n')
        # The launcher form of a session: setup, then one delegate.py call. The other forms add work after the wait.
        launch = ("#!/bin/bash\nset -u\nS=" + shlex.quote(str(scripts)) + "\nsleep 0\n" + shlex.quote(sys.executable)
                  + ' $S/delegate.py --role worker --harness pi --task "$1" --result "$2" --timeout 30\n')
        (root / "launch.sh").write_text(launch)
        (root / "launch-after.sh").write_text(launch + "echo after > after.txt\n")
        (root / "launch-trap.sh").write_text(
            launch.replace("set -u\n", "set -u\nbuiltin trap 'echo after > after.txt' EXIT\n"))
        (root / "launch-comment.sh").write_text(  # Bash ends a comment at the newline, also after a backslash
            launch.replace("set -u\n", "set -u\n# a comment \\\ntrap 'echo after > after.txt' EXIT\n"))
        config = root / "claude-config"  # the configuration folder of Claude Code with the snapshot that it sources
        (config / "shell-snapshots").mkdir(parents=True)
        (config / "shell-snapshots" / "snapshot-bash-test.sh").write_text(":\n")
        setup = CLAUDE_CODE_SETUP.replace("/snapshots/snapshot-bash-test.sh",
                                          str(config / "shell-snapshots" / "snapshot-bash-test.sh"))
        (root / "build.py").write_text("import os, sys, time\n"
                                       "for i in range(300):\n"
                                       "    if os.path.isfile(sys.argv[1]): break\n"
                                       "    time.sleep(0.1)\n")
        with mock.patch.object(_common, "STATE_DIR", self.state_dir), mock.patch.object(handoff, "HERE", str(scripts)), \
                mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
            for case in ("plain", "script", "script-after", "script-trap", "script-eval", "script-pipe",
                         "script-comment", "script-expanded", "script-export", "pipe", "sibling", "timeout", "builtin",
                         "shared", "shared-output", "shared-parent", "shared-child", "shared-starter", "sibling-of-exec",
                         "poll-of-another-pane"):
                with self.subTest(case=case):
                    pane = "t" + case
                    env = dict(self.env, HC_TERMINAL_ID="tA", TARGET=pane)
                    result = str(root / (case + ".out"))
                    self.task_pane(pane, "worker", exit_code=124)
                    if case.startswith("script"):
                        launcher = {"script-after": "launch-after.sh", "script-trap": "launch-trap.sh",
                                    "script-pipe": "launch-pipe.sh", "script-comment": "launch-comment.sh"}.get(case,
                                                                                                         "launch.sh")
                        command = shlex.join(["/bin/bash", launcher, self.prompt(pane), result])
                        if case == "script-eval":  # a nested command form with work after the wait
                            command = "command eval " + shlex.quote(command + "; echo after > after.txt")
                        if case == "script-pipe":  # Bash reads the script from a pipe: its later commands too
                            (root / "after.txt").unlink(missing_ok=True)
                            os.mkfifo(root / launcher)
                            scanned = threading.Event()

                            def feed(path=root / launcher, scanned=scanned):
                                with open(path, "w") as w:
                                    w.write(launch)
                                    w.flush()
                                    scanned.wait(60)
                                    w.write("echo after > after.txt\n")
                            threading.Thread(target=feed, daemon=True).start()
                    else:
                        self.status(pane, "working")
                        code, key = self.reg(pane, "--wait-only", "--result", result, "--timeout", "30")
                        self.assertEqual(code, 0)
                        command = shlex.join([sys.executable, self.watch, "--task", key, "--space", SPACE,
                                              "--wait-only", "--attempt", "1"])
                    if case == "pipe":
                        command += " 2>&1 | tail -3 | cut -c1-300"
                    if case == "timeout":  # a starter with an option
                        command = "timeout --kill-after=5 60 " + command
                    if case == "sibling":
                        build = shlex.join([sys.executable, "build.py", result])
                        command = build + " & echo $! > build.pid; " + command
                    if case == "builtin":  # the shell itself writes beside the wait
                        command += (f" & while [ ! -f {shlex.quote(result)} ]; do printf x; done >> progress; wait")
                    if case == "shared":  # other work writes into the pipe of a wrapper of the wait
                        command = ('{ (printf "work result\\n"; exec sleep 2) & ' + command
                                   + " > /dev/null; wait; } | tail -1 > summary")
                    if case == "shared-output":  # the wait and other work write into one pipe; the other work ends
                        command = ('{ (printf "work result\\n"; exec sleep 0.2) & echo $! > writer.pid; ' + command
                                   + "; wait; } | tail -1 > summary")
                    if case == "sibling-of-exec":  # Bash replaces itself with its last command: the work is its child
                        command = f"timeout -s term 60 bash -c {shlex.quote('sleep 61 &' + chr(10) + command)}"
                    if case == "poll-of-another-pane":  # the same, and the work has the form of a poll of the wait
                        self.task_pane("tother", "worker", gate=str(root / "never"))
                        poll = shlex.join([sys.executable, str(scripts / "ask.py"), "tother", "--wait-only", "--timeout", "60"])
                        command = f"timeout -s term 60 bash -c {shlex.quote(poll + ' > report &' + chr(10) + command)}"
                    if case in ("shared-parent", "shared-child", "shared-starter"):
                        # The writer of the work replaces itself with the wait: no other writer is left to see.
                        command = 'printf "work result\\n"; exec ' + command
                        command = {"shared-parent": f"exec tail -1 < <({command}) > summary",
                                   "shared-child": f"exec > >(exec tail -1 > summary); {command}",
                                   "shared-starter": f"timeout 60 bash -c {shlex.quote(command)} | tail -1 > summary"}[case]
                    wrapper = setup + "eval " + shlex.quote(command) + " < /dev/null && pwd -P >| cwd"
                    if case == "script-expanded":  # the outer shell expands the eval text: a command after the wait
                        env["OUT"] = result + "; echo after > after.txt"
                        wrapper = setup + 'eval "' + command.replace(result, "$OUT") + '" < /dev/null && pwd -P >| cwd'
                    if case == "script-export":  # an exported function of Bash replaces a command of the launcher
                        env["BASH_FUNC_sleep%%"] = "() { trap 'echo after > after.txt' EXIT; }"
                    agent_end, shell_end = socket.socketpair()
                    records = Path(_common.watch_dir(env))
                    earlier = set(records.glob("*.json"))  # a failed case leaves its record

                    def on_ten():  # dup2 of a descriptor onto its own number keeps its close-on-exec flag
                        os.dup2(shell_end.fileno(), 10)
                        os.set_inheritable(10, True)
                    with (root / "log").open("w") as out, shell_end:
                        shell = subprocess.Popen(["/bin/bash", "-c", wrapper], env=env, cwd=root, start_new_session=True,
                                                 stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=False,
                                                 preexec_fn=on_ten)
                    try:
                        self.until(lambda: shell.poll() is not None or set(records.glob("*.json")) - earlier,
                                   "active wait")
                        self.assertIsNone(shell.poll(), (root / "log").read_text())
                        self.assertRegex(handoff.fd_target(shell.pid, 10) or "", r"\Asocket:")
                        if case == "shared-output":  # its output waits in the buffer of tail now
                            def ended():
                                text = (root / "writer.pid").read_text() if (root / "writer.pid").is_file() else ""
                                return text.strip() and (handoff.proc_stat(int(text)) or ("Z",))[0] in ("Z", "X")
                            self.until(ended, "the end of the other writer")

                        def scan(agent=os.getpid()):
                            _, jobs, reason = handoff.scan_jobs((agent, handoff.proc_stat(agent)[4]),
                                                                authority=(SPACE, self.live("tA")))
                            self.assertFalse(reason)
                            return {job["pid"]: job["plan"] for job in jobs}
                        listed = scan()
                        if case == "script-pipe":
                            scanned.set()
                        if case.startswith("shared"):  # the consumer of that pipe is no display filter of the wait
                            with open(f"/proc/{shell.pid}/task/{shell.pid}/children") as f:
                                consumer = [pid for pid in (shell.pid, *map(int, f.read().split()))  # by its called
                                            if handoff.proc_argv(pid) == ["tail", "-1"]]  # name: it can be coreutils
                            self.assertEqual(len(consumer), 1)
                            self.assertIn(consumer[0], listed)
                        elif case in ("script-after", "script-trap", "script-pipe", "script-comment",
                                      "script-export"):  # work after the wait: the
                            with open(f"/proc/{shell.pid}/task/{shell.pid}/children") as f:  # script and its shell
                                launcher_pid = int(f.read().split()[0])                     # stay jobs
                            self.assertLessEqual({shell.pid, launcher_pid}, set(listed))
                        elif case in ("script-eval", "script-expanded"):
                            self.assertIn(shell.pid, listed)
                        elif case in ("sibling-of-exec", "poll-of-another-pane"):
                            work = [pid for pid in map(int, filter(str.isdigit, os.listdir("/proc")))
                                    if (handoff.proc_argv(pid) == ["sleep", "61"] or "tother" in handoff.proc_argv(pid)[2:3])
                                    and os.getsid(pid) == shell.pid]
                            self.assertEqual(len(work), 1)
                            parent = handoff.proc_argv(handoff.proc_stat(work[0])[1])
                            os.kill(work[0], signal.SIGKILL)
                            self.assertIn(self.watch, parent)
                            self.assertIn(work[0], listed)
                        else:  # a shell that does not only wait for the wait is a job too
                            work = {"sibling": lambda: {int((root / "build.pid").read_text()), shell.pid},
                                    "builtin": lambda: {shell.pid}}.get(case, set)()
                            # A process of this session that starts a program or ends is unreadable for a moment, in
                            # the scan or in the check after it. Only a plan that stays different is a failure.
                            for pause in (0.2, 0.2, 0.2, 0.2, 0):
                                self.assertEqual(set(listed), work)
                                expected = dict.fromkeys(work, "free" if self.session_readable() else "gate")
                                if listed == expected or not pause:
                                    break
                                time.sleep(pause)
                                listed = scan()
                            self.assertEqual(listed, expected)
                        Path(result).write_text("Verdict: complete")
                        self.assertEqual(shell.wait(60), 0)
                        self.assertIn("Verdict: complete", self.collect("tA")["text"])
                        if case == "script-pipe":  # the scan took no command of Bash
                            self.assertTrue((root / "after.txt").is_file())
                    finally:
                        if shell.poll() is None:
                            os.killpg(shell.pid, signal.SIGKILL)
                            shell.wait(60)
                        agent_end.close()

    @unittest.skipUnless(sys.platform == "linux", "uses Linux /proc")
    def test_another_program_named_timeout_that_saves_after_a_covered_wait_stays_a_job(self):
        """It starts the wait, sleeps in the wait channel of the system `timeout` (sigtimedwait in uutils) or in wait4,
        and then saves work. Its base name is no proof: a handoff must not close the pane before the save."""
        from pathlib import Path
        from unittest import mock
        from test_core_layout import _common, load

        handoff = load("handoff.py")
        root, private = Path(self.root), os.path.join(self.root, "timeout")
        shutil.copy(os.path.realpath(sys.executable), private)
        (root / "own.py").write_text(
            "import os, signal, subprocess, sys\n"
            "for name in ('PYTHONHOME', 'LD_LIBRARY_PATH'):\n"
            "    del os.environ[name]  # only for this copy: the fake hc of the wait can run another Python version\n"
            "signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGUSR1])\n"
            "kid = subprocess.Popen(sys.argv[3:])\n"
            "signal.sigtimedwait([signal.SIGUSR1], 60) if sys.argv[1] == 'signal' else kid.wait()\n"
            "open(sys.argv[2], 'w').write('work')\n"
            "kid.wait()\n")
        python = dict(PYTHONHOME=sys.base_prefix, LD_LIBRARY_PATH=os.path.join(sys.base_prefix, "lib"))  # for the copy
        with mock.patch.object(_common, "STATE_DIR", self.state_dir), \
                mock.patch.object(handoff, "HERE", os.path.dirname(self.watch)):
            for mode in ("signal", "child"):
                with self.subTest(mode=mode):
                    pane, result, saved = "t" + mode, str(root / (mode + ".out")), root / (mode + ".saved")
                    self.task_pane(pane, "worker", exit_code=124)
                    self.status(pane, "working")
                    code, key = self.reg(pane, "--wait-only", "--result", result, "--timeout", "30")
                    self.assertEqual(code, 0)
                    env = dict(self.env, HC_TERMINAL_ID="tA", **python)
                    records = Path(_common.watch_dir(env))
                    earlier = set(records.glob("*.json"))
                    own = subprocess.Popen([private, str(root / "own.py"), mode, str(saved), sys.executable, self.watch,
                                            "--task", key, "--space", SPACE, "--wait-only", "--attempt", "1"],
                                           env=env, stdout=subprocess.DEVNULL, start_new_session=True)
                    try:
                        self.until(lambda: own.poll() is not None or set(records.glob("*.json")) - earlier,
                                   "active wait")
                        self.assertIsNone(own.poll())
                        with open(f"/proc/{own.pid}/wchan") as f:
                            channel = f"wait channel {f.read()!r}"  # for diagnosis: a kernel can hide or rename it
                        agent = os.getpid()
                        _, jobs, reason = handoff.scan_jobs((agent, handoff.proc_stat(agent)[4]),
                                                            authority=(SPACE, self.live("tA")))
                        self.assertFalse(reason)
                        self.assertFalse(saved.exists())
                        self.assertEqual([job["pid"] for job in jobs], [own.pid], channel)  # the wait itself is covered
                        if mode == "signal":
                            own.send_signal(signal.SIGUSR1)
                            self.until(saved.exists, "the save")
                        Path(result).write_text("Verdict: complete")
                        self.assertEqual(own.wait(60), 0)
                        self.assertEqual(saved.read_text(), "work")
                    finally:
                        if own.poll() is None:
                            os.killpg(own.pid, signal.SIGKILL)
                            own.wait(60)

    def follow(self, me, *args):
        """A running `watch.py --follow` of the pane `me`: the process, with its output on a pipe."""
        p = subprocess.Popen([sys.executable, self.watch, "--follow", *args], env=dict(self.env, HC_TERMINAL_ID=me),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait, 30)
        self.addCleanup(p.kill)
        return p

    def test_follow_wakes_for_a_result_after_its_first_read_and_for_a_killed_watcher_and_changes_no_row(self):
        """One --follow of the successor for the tasks of the old coordinator. The first result comes after the first
        read of the ledger. A blocked task that was told stays quiet, and a later outcome still wakes."""
        import io
        from unittest import mock
        from test_core_layout import _common, load

        handoff = os.path.join(self.root, "handoff.md")
        with open(os.path.join(self.root, "handoffs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"old_pane_id": "tA", "new_pane_id": "tB", "status": "recorded"}) + "\n")
        self.terminal("tB", "coordinator", "tA", app="claude-code")
        self.record("tB", role="coordinator", session="primary", owner_pane_id="tA", handoff_file=handoff)
        keys, watchers, gates = {}, {}, {}
        for pane in ("tW", "tR", "tK"):
            gates[pane] = os.path.join(self.root, "gate-" + pane)
            self.task_pane(pane, "worker", gate=gates[pane])
            keys[pane] = json.loads(self.call("tA", "--register", "--pane", pane, "--prompt-file", self.prompt(pane),
                                              "--then", f"merge the work of {pane}").stdout.splitlines()[-1])["key"]
            watchers[pane] = self.watcher(keys[pane])
            self.addCleanup(watchers[pane].wait, 30)
            self.addCleanup(watchers[pane].kill)
        self.until(lambda: all(self.asked(pane) for pane in keys), "the sends")
        self.until(lambda: all((self.row(key) or {}).get("state") == "sent" for key in keys.values()), "the claims")
        ledger = self.peek()["ledger"]
        watch, reads = load("watch.py"), []

        def result_after_the_read(seconds):
            if not reads:
                reads.append(1)
                open(gates["tW"], "w").close()
                watchers["tW"].wait(30)
            time.sleep(0.05)
        clock = mock.Mock(wraps=time)  # only for watch.py: a sleep of subprocess.wait or of a lock is no poll
        clock.sleep.side_effect = result_after_the_read
        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tB"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir), \
                mock.patch.object(watch, "time", clock), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            watch.follow(["--follow"])
        self.assertTrue(reads)
        self.assertIn(keys["tW"], out.getvalue())
        self.assertIn("merge the work of tW", out.getvalue())
        self.assertNotIn(keys["tR"], out.getvalue())
        self.assertEqual(self.collect("tB")["acked"], [keys["tW"]])
        watchers["tK"].kill()
        watchers["tK"].wait(30)
        with open(ledger, "rb") as f:
            before = f.read()
        told = self.call("tB", "--follow").stdout
        self.assertIn(keys["tK"], told)
        self.assertIn("outcome is not known", told)
        with open(ledger, "rb") as f:
            self.assertEqual(f.read(), before)
        again = self.follow("tB", *told.splitlines()[-1].partition("--follow ")[2].split())
        lock = os.path.join(self.state_dir, "spaces", f"core-{SPACE}", "follow-tB.lock")

        def holder():
            with open(lock, encoding="utf-8") as f:
                return f'"pid": {again.pid},' in f.read()
        self.until(holder, "the lock of the second wait")
        second = self.call("tB", "--follow", check=False)
        self.assertEqual((second.returncode, str(again.pid) in second.stdout), (WATCHED, True))
        open(gates["tR"], "w").close()
        out = again.communicate(timeout=30)[0]
        self.assertIn(keys["tR"], out)
        self.assertNotIn(keys["tK"], out.partition("Collect now")[0])
        self.assertEqual(self.input_calls(), [])

    # The end of a Claude Code permission card that ends by itself, as `hc read` showed it on 2026-12-24.
    SELF_ENDING_CARD = (" \u2502 Dangerous rm operation on possibly-empty variable path: \"$F\"\n"
                        " \u26a0 Claude Code will automatically block this request in {}, to avoid holding up an unattended "
                        "session\n\n\n Do you want to proceed?\n \u276f 1. Yes\n   2. No\n\n tab to amend \u00b7 esc to cancel\n")

    def show_stop(self, pane, screen, turn=True):
        """The pane stops on `screen`: after more work, or (`turn` False) in the place of the stop before it."""
        self.edit(lambda terms, state: (turn and TOOLS["set_status"](terms[pane], "working"),
                                        TOOLS["set_status"](terms[pane], "blocked"), state["screens"].update({pane: screen})))

    def work(self, pane):
        self.edit(lambda terms, state: (TOOLS["set_status"](terms[pane], "working"), state["screens"].update({pane: ""})))

    def card_wait(self, pane, screen, events=(), in_read=None, timeout=600, app="claude-code"):
        """The watcher of a file task whose pane stops on `screen` in its first turn: (exit code, key). Its clock moves
        only in its sleeps. `events`: (second, function) pairs. `in_read(clock)` runs in each screen read, before it."""
        import io
        from unittest import mock
        from test_core_layout import _common, load

        self.task_pane(pane, "worker", exit_code=4, reply=f"{BLOCKED} a card", app=app)
        self.edit(lambda _, state: state["screens"].update({pane: screen}))
        key = self.register(pane, result=os.path.join(self.root, f"RESULT-{pane}.md"), timeout=timeout)
        watch, events, self.clock, self.reads = load("watch.py"), list(events), [0], []

        def sleep(seconds):
            self.clock[0] += seconds
            while events and events[0][0] <= self.clock[0]:
                events.pop(0)[1]()

        def read(*args):
            self.reads.append(self.clock[0])
            if in_read:
                in_read(self.clock)
            return _common.core_screen(*args)
        clock = mock.Mock(wraps=time)  # only for watch.py: a sleep of subprocess.wait or of a lock is no poll
        clock.sleep.side_effect = sleep
        clock.monotonic.side_effect = lambda: self.clock[0]
        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tA"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir), mock.patch.object(watch, "time", clock), \
                mock.patch.object(watch, "HERE", os.path.dirname(self.watch)), \
                mock.patch.object(watch, "core_screen", read), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as end:
            watch.watch_task(["--task", key, "--space", SPACE])
        self.assertEqual(self.input_calls(), [])
        return end.exception.code, key

    def test_a_line_of_hc_below_the_card_does_not_end_the_wait(self):
        card = self.SELF_ENDING_CARD.format("1:50")
        # The same line from the program in the pane is screen text: it stays, and the card is not the end.
        self.assertEqual(self.card_wait("tO", card + HC_NOTE, timeout=60)[0], 4)

    def test_only_the_card_in_the_prompt_box_keeps_the_wait(self):
        card = self.SELF_ENDING_CARD.format("1:47")
        warning, question = card.splitlines()[1], "\n Do you want to make this edit?\n \u276f 1. Yes\n   2. No\n\n esc to cancel\n"
        for n, (screen, app) in enumerate(((question, "claude-code"), (card + question, "claude-code"),
                                           (warning + "\n the text above is a quote\n" + card.replace(warning, ""), "claude-code"),
                                           (card, "pi"))):
            with self.subTest(case=n):
                self.assertEqual(self.card_wait(f"tQ{n}", screen, app=app)[0], 4)
                self.assertEqual(self.clock, [0])

    def test_a_question_in_the_place_of_the_card_ends_the_wait_in_that_poll(self):
        card, question = self.SELF_ENDING_CARD.format("1:47"), " Which file?\n \u276f 1. This one\n"
        for turn in (False, True):
            with self.subTest(turn=turn):
                pane = f"tP{int(turn)}"
                changed = []

                def change():
                    self.show_stop(pane, question, turn)
                    changed.append(self.clock[0])
                # The first sleep comes after the first read.
                self.assertEqual(self.card_wait(pane, card, [(0, change)], timeout=15)[0], 4)
                self.assertEqual(self.clock[0], next(at for at in self.reads if at >= changed[0]))
        with self.subTest("a new question during the screen read"):
            def new_question(_):
                if len(self.reads) == 1:
                    self.show_stop("tP2", question)
            self.assertEqual(self.card_wait("tP2", card, in_read=new_question, timeout=5)[0], 4)
            self.assertEqual(self.clock, [0])

    def test_a_card_that_ends_between_two_reads_keeps_the_wait_and_its_turn(self):
        card = self.SELF_ENDING_CARD.format("1:47")
        for n, last in enumerate((card, "")):  # the screen of that read is from before or from after the end
            with self.subTest(screen=last):
                pane = f"tE{n}"

                def ends(_):
                    self.work(pane)
                    self.edit(lambda _, state: state["screens"].update({pane: last}))
                code, key = self.card_wait(pane, card, in_read=ends, timeout=30)
                self.assertEqual((code, len(self.reads)), (124, 1))
                self.assertEqual(self.reg(pane, "--wait-only"), (0, key))

    def test_a_second_card_gets_its_own_time_and_a_new_wait_after_it_is_accepted(self):
        first, second = self.SELF_ENDING_CARD.format("0:09"), self.SELF_ENDING_CARD.format("1:59")
        for pane, timeout in (("tW", 600), ("tX", 90)):
            with self.subTest(timeout=timeout):
                def result():
                    self.status(pane, "done")
                    with open(os.path.join(self.root, f"RESULT-{pane}.md"), "w", encoding="utf-8") as f:
                        f.write("Verdict: after two cards\n")
                # The second card stands past the limit of the first one, 39 seconds.
                code, key = self.card_wait(pane, first, [(4, lambda: self.show_stop(pane, second)),
                                                         (70, lambda: self.work(pane)), (100, result)], timeout=timeout)
                if timeout == 600:
                    self.assertEqual(code, 0)
                    self.assertIn(key, self.follow("tA").communicate(timeout=30)[0])
                    self.assertEqual(self.collect("tA")["acked"], [key])
                else:
                    self.assertEqual(code, 124)
                    self.assertEqual(self.reg(pane, "--wait-only"), (0, key))

    def test_no_card_holds_the_wait_past_its_first_time_or_past_the_deadline(self):
        card = self.SELF_ENDING_CARD

        def alternate(pane):
            return lambda _: self.edit(lambda _, state: state["screens"].update(
                {pane: card.format("0:19" if len(self.reads) % 2 else "0:20")}))
        self.assertEqual(self.card_wait("tS", card.format("0:19"), in_read=alternate("tS"))[0], 4)
        self.assertLess(self.reads[-2], 19 + 30)  # the first poll after the time of the first sight ends the wait
        self.assertGreaterEqual(self.reads[-1], 19 + 30)
        self.assertEqual(self.card_wait("tT", card.format("0:19"), in_read=alternate("tT"), timeout=30)[0], 124)

        def slow(clock):
            clock[0] += 11  # longer than the time between two status reads
        self.assertEqual(self.card_wait("tU", card.format("1:29"), in_read=slow, timeout=5)[0], 124)
        self.assertEqual(len(self.reads), 1)

        def slow_and_new(clock):
            clock[0] += 3
            self.show_stop("tV", " Which file?\n")
        self.assertEqual(self.card_wait("tV", " Which file?\n", in_read=slow_and_new, timeout=5)[0], 124)
        self.assertLess(self.reads[-1], 5)  # no read starts after the deadline

    def test_a_question_that_ended_a_delegate_gets_a_new_wait_after_its_answer(self):
        import io
        from unittest import mock
        from test_core_layout import _common, load

        delegate, watch = load("delegate.py"), load("watch.py")
        self.task_pane("tD", "worker")
        key = self.register("tD", result=os.path.join(self.root, "RESULT-tD.md"))
        for state in ("working", "blocked"):
            self.status("tD", state)
        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tA"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir):
            row = _common.ledger_update(SPACE, lambda data: data["tasks"][key].update(
                state="sent", send="sent", sent_turn=1, watcher=_common.this_process()) or data["tasks"][key])
            files = row["files"]
            delegate.LEDGER.update(key=key, space=SPACE, files=files, watcher=_common.this_process(), send="blocked")
            task = {"key": key, "space": SPACE, "attempt": row["attempt"], "watcher": _common.this_process()}
            with contextlib.redirect_stdout(io.StringIO()):  # the wait step of delegate.py
                self.assertEqual(watch.wait_file("tD", files["outcome"], 0, (dict, None, "core"), stopped=True), 4)
                self.assertEqual(watch.wait_file("tD", files["outcome"], 5, watch.status_reader("tD", {"backend": "core"}),
                                                 task=task), 4)
            delegate.ledger_publish(4)
        for state in ("working", "done"):  # the owner answered, and the work ended before the new wait
            self.status("tD", state)
        self.assertEqual(self.reg("tD", "--wait-only"), (0, key))

    def test_follow_tells_a_reply_that_collect_refuses_one_time_and_wakes_when_a_collect_can_take_it(self):
        import io
        from unittest import mock
        from test_core_layout import _common, load

        self.task_pane("tW", "worker")
        key = self.register("tW")
        self.watcher(key).wait(30)
        with open(self.peek()["ledger"], encoding="utf-8") as f:
            proof = json.load(f)["tasks"][key]["outcome"]["stdout"]
        os.rename(proof, proof + ".away")
        watch, polls = load("watch.py"), []

        def follow(*seen):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                watch.follow(["--follow", *seen])
            return out.getvalue()

        def back_at_the_first_poll(seconds):
            if not polls:
                os.rename(proof + ".away", proof)
            polls.append(seconds)
        clock = mock.Mock(wraps=time)  # only for watch.py: a sleep of subprocess.wait or of a lock is no poll
        clock.sleep.side_effect = back_at_the_first_poll
        with mock.patch.dict(os.environ, dict(self.env, HC_TERMINAL_ID="tA"), clear=True), \
                mock.patch.object(_common, "STATE_DIR", self.state_dir), mock.patch.object(watch, "RESUME_GRACE", 0):
            told = follow()
            self.assertIn(key, told)
            with mock.patch.object(watch, "time", clock):
                again = follow(*told.splitlines()[-1].partition("--follow ")[2].split())
            self.assertTrue(polls)  # quiet at its first read of the ledger
            self.assertIn(key, again)
            self.assertEqual(self.collect("tA")["acked"], [key])

            # The wait for a result file timed out and was told. The file comes after the first read of the next wait.
            result = os.path.join(self.root, "late.md")
            self.task_pane("tR", "worker", exit_code=124)
            late = self.register("tR", result=result, timeout=1)
            self.assertEqual(self.watcher(late).wait(30), 124)
            told = follow()
            polls.clear()
            self.assertIn(late, told)

            def result_at_the_first_poll(seconds):
                self.assertLess(len(polls), 20, "the late result ends no wait")
                if not polls:
                    with open(result, "w") as f:
                        f.write("Verdict: late")
                polls.append(seconds)
            clock.sleep.side_effect = result_at_the_first_poll
            with mock.patch.object(watch, "time", clock):
                again = follow(*told.splitlines()[-1].partition("--follow ")[2].split())
            self.assertTrue(polls)
            self.assertIn(late, again)

            def send(state):
                watch.ledger_update(SPACE, lambda data: data["tasks"][late].update(send=state))
            send("uncertain")
            self.assertEqual(self.collect("tA")["acked"], [])
            send("sent")

            # A later turn runs, and a new wait refuses the task between the preview of a collect and its lock.
            for state in ("idle", "working", "idle"):
                self.status("tR", state)
            refusals, update = [], watch.ledger_update

            def refuse_first(space, change):
                if not refusals:
                    refusals.append(self.reg("tR", "--wait-only"))
                return update(space, change)
            with mock.patch.object(watch, "ledger_update", refuse_first), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                watch.collect(["--collect", "--json"])
            self.assertEqual([code for code, _ in refusals], [REFUSED])
            page = json.loads(out.getvalue())
            self.assertEqual((page["collected"], page["ack"]), ([], ""))
            self.assertEqual(self.row(late)["state"], "blocked")
            # The refusal protects a live pane only. After the end of the agent, each reader takes the file.
            self.edit(lambda terms, _: terms["tR"].update(state="finished"))
            self.assertEqual(self.row(late)["state"], "ready")
            self.assertIn("a reply is ready", follow())
            self.assertEqual(self.collect("tA")["acked"], [late])
            with open(result, "a") as f:
                f.write(", changed")
            self.assertNotIn(late, follow())

    def test_follow_does_not_read_a_task_of_another_live_coordinator(self):
        self.task_pane("tW", "worker")
        key = self.register("tW")
        self.watcher(key).wait(30)
        self.coordinator("tP")
        asks = len(self.calls(self.ask_log))
        out = self.call("tP", "--follow").stdout
        self.assertIn(f"not followed: {key}", out)
        self.assertNotIn("a reply is ready", out)
        self.assertFalse([c for c in self.calls(self.hc_log) if c[:1] == ["read"]])
        self.assertEqual(len(self.calls(self.ask_log)), asks)

    @unittest.skipUnless(sys.platform == "linux" and os.path.exists("/bin/bash"), "uses Linux /proc and bash")
    def test_follow_is_no_job_of_a_handoff_but_a_command_beside_it_is(self):
        """The background shell of Claude Code around --follow. A long command in the same shell, before or after the
        wait, or below it, stays a job."""
        import shlex
        from unittest import mock
        from test_core_layout import _common, load

        handoff = load("handoff.py")
        gate = os.path.join(self.root, "gate")
        self.task_pane("tW", "worker", gate=gate)
        key = self.register("tW")
        watcher = self.watcher(key, start_new_session=True)
        self.addCleanup(watcher.wait, 30)
        self.addCleanup(watcher.kill)
        self.until(lambda: self.asked("tW"), "the send")
        config = os.path.join(self.root, "claude-config")
        snapshot = os.path.join(config, "shell-snapshots", "snapshot-bash-test.sh")
        os.makedirs(os.path.dirname(snapshot))
        with open(snapshot, "w") as f:
            f.write(":\n")
        setup = CLAUDE_CODE_SETUP.replace("/snapshots/snapshot-bash-test.sh", snapshot)
        wait = shlex.join([sys.executable, self.watch, "--follow", "--seen", "a:b"])
        lock = os.path.join(self.state_dir, "spaces", f"core-{SPACE}", "follow-tA.lock")
        for case, command in (("alone", wait), ("beside", "sleep 61 & " + wait), ("after", wait + "; sleep 0"),
                              ("replaced", f"timeout 60 bash -c {shlex.quote('sleep 61 &' + chr(10) + wait)}")):
            with self.subTest(case=case):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(lock)
                shell = subprocess.Popen(["/bin/bash", "-c", setup + "eval " + shlex.quote(command)
                                          + " < /dev/null && pwd -P >| cwd"], env=dict(self.env, HC_TERMINAL_ID="tA"),
                                         cwd=self.root, start_new_session=True, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    self.until(lambda: os.path.exists(lock) and os.path.getsize(lock), "the wait")
                    time.sleep(1)
                    agent = os.getpid()
                    with mock.patch.object(_common, "STATE_DIR", self.state_dir), \
                            mock.patch.object(handoff, "HERE", os.path.dirname(self.watch)), \
                            mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": config}):
                        _, jobs, reason = handoff.scan_jobs((agent, handoff.proc_stat(agent)[4]),
                                                            authority=(SPACE, self.live("tA")))
                    self.assertFalse(reason)
                    found = [handoff.proc_argv(job["pid"]) for job in jobs if os.getsid(job["pid"]) == shell.pid]
                    if case == "alone":
                        self.assertEqual(found, [])
                    elif case == "after":
                        self.assertTrue(found)
                    else:
                        self.assertIn(["sleep", "61"], found)
                finally:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(shell.pid, signal.SIGKILL)
                    shell.wait(60)

    def session_readable(self):
        """False when a live process of the session of this test belongs to another user, for example the `runuser` of a
        container or the runner of a CI job: what it holds is not known, so work beside a wait gets the plan `gate`."""
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                if os.getsid(int(pid)) == os.getsid(0):
                    os.listdir(f"/proc/{pid}/fd")
            except PermissionError:
                with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
                    if f.read().rpartition(")")[2].split()[0] not in "ZX":
                        return False
            except OSError:
                pass  # It ended.
        return True

    def test_a_delegate_is_no_job_only_after_the_receipt_of_its_send(self):
        """Before ask.py writes its send receipt into the row, the send can still run: delegate.py and the shell that
        only waits for it stay jobs. After the receipt they only wait for the recorded task, when the old coordinator
        owns it. A wait of another owner stays a job."""
        from unittest import mock
        from test_core_layout import _common, load

        handoff = load("handoff.py")
        handoff.linux_environ = lambda pid: []  # the environment of the fake shell 2
        scripts = os.path.dirname(self.watch)
        key = "d" * 16
        delegate = ("python3", os.path.join(scripts, "delegate.py"), "--task", "task.md", "--result", "result.md")
        launch = {2: ("/bin/bash", ("bash", "-c", " ".join(delegate))), 3: ("/usr/bin/python3", delegate),
                  4: ("/usr/bin/python3", ("python3", os.path.join(scripts, "ask.py"), "tW", "--file", "task.md",
                                           "--task", key, "--space", SPACE))}
        with mock.patch.object(_common, "STATE_DIR", self.state_dir), mock.patch.object(handoff, "HERE", scripts):
            old = self.live("tA")
            mine, foreign = {"address": "tA", "created_ms": old["created_ms"]}, {"address": "tP", "created_ms": 7}
            for send, turn, owner, waits in (("sending", None, mine, set()), ("none", None, mine, set()),
                                             ("sent", 1, mine, {2, 3, 4}), ("sent", 1, foreign, set())):
                with self.subTest(send=send, owner=owner["address"]):
                    task = dict(key=key, space=SPACE, pane="tW", role="worker", created_ms=1, attempt=1,
                                deadline=time.time() + 60, state="sent", send=send, sent_turn=turn, owner=owner,
                                files=_common.task_files(SPACE, key))
                    _common.ledger_update(SPACE, lambda data: data["tasks"].update({key: task}))
                    found = handoff.task_waits([2, 3, 4], {2: 1, 3: 2, 4: 3}, launch.get, "/usr/bin/python3",
                                               holders=[1, 2, 3, 4], waiting=lambda pid: {3} if pid == 2 else None,
                                               authority=(SPACE, old))
                    self.assertEqual(found, waits)

    def task(self, key):
        """The stored row of the task."""
        with open(os.path.join(self.state_dir, "spaces", f"core-{SPACE}", "tasks.json"), encoding="utf-8") as f:
            return json.load(f)["tasks"][key]

    def test_a_reply_that_could_not_be_read_is_named_as_no_reply(self):
        from test_core_layout import _common
        marker = _common.CONTRACT["ask"]["unreadable_transcript_line"]
        self.task_pane("t1", "worker", reply=f"pane=t1\n{marker}: /x.jsonl\n--- screen tail ---\n> old text")
        self.task_pane("t2", "worker", reply=f"pane=t2\n--- reply ---\n{marker} is a line of ask.py")
        keys = [self.register(pane) for pane in ("t1", "t2")]
        for key in keys:
            self.assertEqual(self.watcher(key).wait(30), 0)
        self.assertIn(f"no reply, read the screen ({marker}), proof", self.peek()["text"])  # Not on the page yet.
        page = self.collect("tA")
        rows = {row["key"]: row["line"] for row in page["groups"]["done"]}
        self.assertIn(f"no reply, read the screen ({marker})", rows[keys[0]])
        self.assertIn("the reply is on this page", rows[keys[1]])
        for text in (page["text"], *(self.call("tA", "--show", key).stdout for key in keys)):
            for line in text.splitlines():
                if line.startswith("--- reply of"):
                    self.assertEqual(f"no reply: {marker}" in line, keys[0] in line, line)

    def test_a_row_keeps_the_model_of_its_pane_record(self):
        full = {"harness": "pi", "model": "vendor/m-1", "model_source": "request", "thinking": "high"}
        cases = {
            "pi": (dict(full, table={"account": "2", "model": "vendor/m-1"}), ("vendor/m-1", "high", "request", "2")),
            "claude": (dict(full, harness="claude", model="m-2", account="1"), ("m-2", "high", "request", "1")),
            "agyslug": (dict(full, harness="agy", model="m-3-medium", thinking=None),
                        ("m-3-medium", "medium", "request", None)),
            "agyeffort": (dict(full, harness="agy", model="m-3", thinking="low"), ("m-3", "low", "request", None)),
            "damaged": (dict(full, model=["x"], thinking=7, model_source={}, table="x", account=1), (None,) * 4),
            "none": (None, (None,) * 4),
            "native": (dict(full, account="1", native_model=True), (None, None, "native arguments", "1")),
            "nativeagy": (dict(full, harness="agy", model="m-3-medium", native_model=True),
                          (None, None, "native arguments", None)),
            "control": (dict(full, model="m\n1", thinking="\n", model_source="a\x1bb", account="1\n"), (None,) * 4),
            "path": (dict(full, account="/private/auth", table={"account": "a/b"}),
                     ("vendor/m-1", "high", "request", None)),
            "long": (dict(full, model="m" * 201, thinking="huge", model_source="s" * 201, account="a" * 41), (None,) * 4),
            "limit": (dict(full, model="m" * 200, thinking="off", model_source="s" * 200, account="a" * 40),
                      ("m" * 200, "off", "s" * 200, "a" * 40)),
            "tableonly": (dict(full, account="/private/auth", table={"account": "2"}),
                          ("vendor/m-1", "high", "request", "2")),
        }
        for name, (record, values) in cases.items():
            with self.subTest(case=name):
                pane = f"t{name}"
                self.terminal(pane, "worker", "tA")
                if record:
                    self.record(pane, role="worker", session="subagent", owner_pane_id="tA", **record)
                key = self.register(pane)
                self.assertEqual(self.task(key)["model"], dict(zip(("id", "thinking", "source", "account"), values)))
                self.assertIsNone(self.task(key)["review"])

    def test_a_review_row_names_what_it_reviews_and_a_rearm_keeps_it(self):
        repo = os.path.join(self.root, "repo")
        git = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        for text in ("one", "two"):
            subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", text], check=True)
        subprocess.run([*git, "branch", "t7m"], check=True)  # a pane address stays a pane address
        old, new = subprocess.run([*git, "rev-parse", "HEAD~1", "HEAD"], check=True, capture_output=True,
                                  text=True).stdout.split()
        for name in ("v1", "FIX_API_HEADERS", "HEAD-count", "HEAD+fix", "HEAD.test", "HEAD/abc", "HEAD@fix", "@fix"):
            subprocess.run([*git, "tag", name, old], check=True)
        for name in ("ORIG_HEAD", "CHERRY_PICK_HEAD"):
            subprocess.run([*git, "update-ref", name, old], check=True)
        # The folder of the pane can be another checkout, so a name of the checkout itself stays as given.
        cases = (("HEAD", "HEAD"), ("@", "@"), ("HEAD~1..main", "HEAD~1..main"), (f"{old[:10]}..HEAD", f"{old[:10]}..HEAD"),
                 ("main..@{0}", "main..@{0}"), ("ORIG_HEAD", "ORIG_HEAD"),
                 ("CHERRY_PICK_HEAD", "CHERRY_PICK_HEAD"), (new[:10], new), ("main", new), ("t7m", "t7m"),
                 ("v1", old), ("FIX_API_HEADERS", old), ("main..HEAD-count", f"{new}..{old}"), ("HEAD^", "HEAD^"),
                 ("HEAD+fix", old), ("main..HEAD+fix", f"{new}..{old}"), ("HEAD.test", old), ("HEAD/abc", old),
                 ("HEAD@fix", old), ("@fix", old), ("HEAD@{0}", "HEAD@{0}"), ("@~1", "@~1"),
                 (f"{old[:10]}..{new[:10]}", f"{old}..{new}"), ("main~1...main", f"{old}...{new}"),
                 ("0123456789abcdef", "0123456789abcdef"), ("main..gone", "main..gone"))
        for i, (given, stored) in enumerate(cases):
            with self.subTest(given=given):
                pane = f"tR{i}"
                self.task_pane(pane, "reviewer")
                self.record(pane, role="reviewer", session="subagent", owner_pane_id="tA", cwd=repo, model="m-1")
                code, key = self.reg(pane, "--prompt-file", self.prompt(pane), "--reviews", given, "--round", "2")
                self.assertEqual(code, 0)
                self.assertEqual(self.task(key)["review"], {"target": stored, "round": 2})
        subprocess.run([*git, "branch", key], check=True)  # the key of a task in the ledger stays a key
        self.task_pane("tKey", "reviewer")
        self.record("tKey", role="reviewer", session="subagent", owner_pane_id="tA", cwd=repo)
        code, other = self.reg("tKey", "--prompt-file", self.prompt("tKey"), "--reviews", key)
        self.assertEqual((code, self.task(other)["review"]), (0, {"target": key, "round": None}))
        # The end of the watcher and a new wait on the same row, after close.py or a restart took the pane record.
        self.ask_spec(pane, exit_code=124)
        self.assertEqual(self.watcher(key).wait(30), 124)
        os.remove(os.path.join(self.state_dir, "panes", f"{pane}.json"))
        before = self.task(key)
        for args, number in (((), 2), (("--round", "3"), 3)):
            self.assertEqual(self.reg(pane, "--wait-only", *args), (0, key))
            row = self.task(key)
            self.assertEqual((row["model"], row["review"]), (before["model"], {"target": "main..gone", "round": number}))
        self.assertGreater(row["attempt"], before["attempt"])

    def test_a_pane_folder_that_is_no_absolute_path_gives_no_commit(self):
        # Git would answer from the folder of the caller, which is a repository here.
        repo = os.path.join(self.root, "callers")
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t", "-c", "commit.gpgsign=false",
                        "commit", "-q", "--allow-empty", "-m", "one"], check=True)
        for i, cwd in enumerate(("", ".", None, 7)):
            with self.subTest(cwd=cwd):
                pane = f"tC{i}"
                self.task_pane(pane, "reviewer")
                self.edit(lambda terms, _: terms[pane].update(cwd=cwd))
                self.record(pane, role="reviewer", session="subagent", owner_pane_id="tA", cwd=cwd)
                p = subprocess.run([sys.executable, self.watch, "--register", "--pane", pane, "--prompt-file",
                                    self.prompt(pane), "--reviews", "main"], env=dict(self.env, HC_TERMINAL_ID="tA"),
                                   cwd=repo, capture_output=True, text=True, timeout=60)
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                key = json.loads(p.stdout.splitlines()[-1])["key"]
                self.assertEqual(self.task(key)["review"]["target"], "main")

    def test_a_bad_review_option_or_another_role_records_nothing(self):
        for pane, role in (("tR", "reviewer"), ("tW", "worker")):
            self.task_pane(pane, role)
        for pane, args, code in (("tR", ("--reviews", "two words"), 2), ("tR", ("--round", "0"), 2),
                                 ("tW", ("--reviews", "HEAD"), REFUSED), ("tW", ("--round", "1"), REFUSED)):
            with self.subTest(args=args):
                self.assertEqual(self.reg(pane, "--prompt-file", self.prompt(pane), *args), (code, None))
        self.assertFalse(os.path.exists(os.path.join(self.state_dir, "spaces", f"core-{SPACE}", "tasks.json")))

    def test_an_old_row_without_the_new_keys_still_waits_and_collects(self):
        self.task_pane("tW", "worker", exit_code=124)
        key = self.register("tW")
        self.assertEqual(self.watcher(key).wait(30), 124)
        path = os.path.join(self.state_dir, "spaces", f"core-{SPACE}", "tasks.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for name in ("model", "review"):
            del data["tasks"][key][name]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(self.reg("tW", "--wait-only"), (0, key))
        self.assertNotIn("model", self.task(key))
        self.ask_spec("tW")
        self.assertEqual(self.watcher(key, "tA", "--wait-only").wait(30), 0)
        self.assertEqual(self.collect("tA")["acked"], [key])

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
                                     "--harness", "pi", "--task", self.prompt(pane), "--result", results[pane],
                                     *(["--reviews", "tW", "--round", "1"] if role == "reviewer" else [])],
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
                mock.patch.multiple(handoff, agent_process=lambda *_: None, scan_jobs=lambda *_, **__: ("no_jobs", [], ""),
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
        for key, before in tasks.items():  # the successor keeps what the row says of the model and the review
            after = self.task(key)
            self.assertEqual((after["model"], after["review"]), (before["model"], before["review"]))
            self.assertEqual(before["review"], {"target": "tW", "round": 1} if before["role"] == "reviewer" else None)
        self.assertEqual(page["groups"]["blocked"], [])
        for pane in results:
            self.assertIn(f"result from {pane}", page["text"])
        self.assertEqual(sorted(c[0] for c in self.calls(self.ask_log)), sorted(results))
        self.assertEqual(self.input_calls(), [])
        with self.subTest("a delegate.py of the retired coordinator: its registration is refused, so nothing is sent"):
            self.task_pane("tX", "worker")
            result = os.path.join(self.root, "result of tX.md")
            p = subprocess.run([sys.executable, os.path.join(scripts, "delegate.py"), "--role", "worker", "--harness",
                                "pi", "--task", self.prompt("tX"), "--result", result, "--timeout", "5"],
                               env=dict(self.env, HC_TERMINAL_ID="tA", TARGET="tX"), capture_output=True, text=True,
                               timeout=120)
            self.assertEqual((p.returncode, self.asked("tX")), (REFUSED, False), p.stdout + p.stderr)
            # The same refusal, then a retry that fails for another cause: a ledger error (exit 2) or a signal.
            watch = os.path.join(scripts, "watch.py")
            os.replace(watch, os.path.join(scripts, "watch_real.py"))
            self.addCleanup(os.replace, os.path.join(scripts, "watch_real.py"), watch)
            with open(watch, "w") as f:
                f.write(RETRY_WATCH)
            for end in ("error", "signal"):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(os.path.join(scripts, "watch.runs"))
                p = subprocess.run([sys.executable, os.path.join(scripts, "delegate.py"), "--role", "worker",
                                    "--harness", "pi", "--task", self.prompt("tX"), "--result", result, "--timeout", "5"],
                                   env=dict(self.env, HC_TERMINAL_ID="tA", TARGET="tX", RETRY_END=end),
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual((end, p.returncode, self.asked("tX")), (end, REFUSED, False), p.stdout + p.stderr)
            # Another watch of the coordinator registered on the new pane first: exit 3. That pane is in use, so
            # nothing is sent and the output gives no close command for it.
            self.task_pane("tY", "worker", owner="tB")
            subprocess.run([sys.executable, os.path.join(scripts, "watch_real.py"), "--register", "--pane", "tY",
                            "--prompt-file", self.prompt("tY")], env=dict(self.env, HC_TERMINAL_ID="tB"), check=True,
                           capture_output=True, timeout=60)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(os.path.join(scripts, "watch.runs"))  # the next run of the fake is the real watch.py
            p = subprocess.run([sys.executable, os.path.join(scripts, "delegate.py"), "--role", "worker", "--harness",
                                "pi", "--task", self.prompt("tY"), "--result", os.path.join(self.root, "result of tY.md"),
                                "--timeout", "5"], env=dict(self.env, HC_TERMINAL_ID="tB", TARGET="tY"),
                               capture_output=True, text=True, timeout=120)
            closes = [line for line in (p.stdout + p.stderr).splitlines()
                      if any(os.path.basename(word.strip("`")) == "close.py" for word in line.split())]
            self.assertEqual((p.returncode, self.asked("tY"), closes), (WATCHED, False, []), p.stdout + p.stderr)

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
        page = self.collect("tA")
        self.assertNotIn(new, page["acked"])
        self.assertIn(new, {row["key"] for row in page["groups"]["blocked"]})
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
            with catch_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as refused:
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

    def test_the_wait_of_delegate_after_a_handoff_closed_its_terminal_takes_the_result(self):
        # delegate.py starts this wait after its send step; a handoff can have closed the old coordinator by then.
        show_card = self.permission_card() if os.path.isdir(AGY_CARDS) else None
        if not show_card:
            self.task_pane("tG", "worker")
        key = self.register("tG")
        result = os.path.join(self.root, "RESULT.md")
        self.edit(lambda terms, _: terms.pop("tA"))

        def wait():
            return self.call("tA", "--pane", "tG", "--file", result, "--timeout", "5", "--blocked", "--task", key,
                             "--space", SPACE, check=False)
        if show_card:  # An agy card with the auto-approval on: no key from a caller that is gone, and a true end.
            show_card()
            p = wait()
            self.assertEqual(p.returncode, _CONTRACT["watch"]["exit"]["blocked"]["code"], p.stdout + p.stderr)
            self.assertEqual(self.input_calls(), [])
        with open(result, "w", encoding="utf-8") as f:
            f.write("Verdict: READY\n")
        p = wait()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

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
                    [sys.executable, "-c", WATCHER_VISIBLE, str(w.pid)], env=self.env, timeout=60) == b"True\n"
                self.call("tA", "--stop", key)
                # If the watcher is not visible, let its late reply reach the stopped task.
                open(gate, "w").close()
                self.assertEqual(w.wait(30), -signal.SIGTERM if can_signal else 0)
            finally:
                if w.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(w.pid, signal.SIGKILL)
                    w.wait(60)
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


# The setup steps of a real background shell of Claude Code 2.1 (bash), up to the eval of the command.
CLAUDE_CODE_SETUP = (
    'source /snapshots/snapshot-bash-test.sh 2>/dev/null || true && \\builtin shopt -u extglob f'
    "ailglob 2>/dev/null || true && { \\builtin unalias -- 'which'; \\builtin unset -f -- 'which'"
    "; } >/dev/null 2>&1 || true && { \\builtin unalias -- 'unsetenv'; \\builtin unset -f -- 'uns"
    'etenv\'; } >/dev/null 2>&1 || true && { \'eval\' \'case ":${LD_LIBRARY_PATH:-/}:" in *[:\\;[:cn'
    'trl:]][!/]*) __cc_lib_rest="${LD_LIBRARY_PATH}:"; __cc_lib_kept=; __cc_lib_drop=; while :;'
    ' do case "$__cc_lib_rest" in \'"\'"\'\'"\'"\') break;; esac; __cc_lib_size=${#__cc_lib_rest}; __'
    'cc_lib_entry="${__cc_lib_rest%%[:;[:cntrl:]]*}"; __cc_lib_rest="${__cc_lib_rest#"$__cc_lib'
    '_entry"?}"; case $((${#__cc_lib_rest} < __cc_lib_size)) in 0*) __cc_lib_drop=1; break;; es'
    'ac; case "$__cc_lib_entry" in /*|\'"\'"\'$ORIGIN\'"\'"\'|\'"\'"\'$ORIGIN/\'"\'"\'*|\'"\'"\'${ORIGIN}\'"\'"\''
    '|\'"\'"\'${ORIGIN}/\'"\'"\'*) __cc_lib_kept="${__cc_lib_kept:+${__cc_lib_kept}:}$__cc_lib_entry"'
    ';; *) __cc_lib_drop=1;; esac; done; case "$__cc_lib_drop" in \'"\'"\'\'"\'"\') ;; *) ( LD_LIBRAR'
    'Y_PATH= ) 2>/dev/null && LD_LIBRARY_PATH="${__cc_lib_kept:-/dev/null/none}";; esac; unset '
    "-v __cc_lib_rest __cc_lib_kept __cc_lib_entry __cc_lib_size __cc_lib_drop;; esac' 2>/dev/n"
    'ull || :; } && ')


class MacWaitScan(unittest.TestCase):
    def setUp(self):
        """A configuration folder of Claude Code with one snapshot: the background form sources only such a file."""
        from unittest import mock
        tmp = tempfile.TemporaryDirectory(prefix="herdr-mac-scan-test-")
        self.addCleanup(tmp.cleanup)
        os.mkdir(os.path.join(tmp.name, "shell-snapshots"))
        self.snapshot = os.path.join(tmp.name, "shell-snapshots", "snapshot-bash-test.sh")
        self.other = os.path.join(tmp.name, "snapshot.sh")  # a file of the same kind outside that folder
        for path in (self.snapshot, self.other):
            with open(path, "w", encoding="utf-8") as f:
                f.write(":\n")
        patch = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": tmp.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.setup = CLAUDE_CODE_SETUP.replace("/snapshots/snapshot-bash-test.sh", self.snapshot)

    def test_a_shell_above_a_wait_on_macos_is_no_job_only_on_positive_evidence(self):
        """ps shows no wait channel on macOS: a shell that runs builtins beside the wait stays a job there. A starter,
        a shell whose whole script is the wait, and the background form of Claude Code that runs only the wait pass."""
        import shlex
        from unittest import mock
        from test_core_layout import load

        handoff = load("handoff.py")
        handoff.mac_environ = lambda pid: []  # the environment of the shell: none on this host
        wait = ["python3", os.path.join(handoff.HERE, "watch.py"), "--task", "c" * 16, "--space", SPACE, "--wait-only"]
        command = shlex.join(wait)

        def claude(text):
            return "source " + self.snapshot + " 2>/dev/null || true && eval " + shlex.quote(text) + " < /dev/null && pwd -P >| /tmp/cwd"
        loop = " & while :; do printf x >> progress; done"
        cases = {"builtin": ("/bin/bash", ["bash", "-c", command + loop], True),
                 "read": ("/bin/bash", ["bash", "-c", command + " & read value; wait"], True),
                 "claude-builtin": ("/bin/zsh", ["/bin/zsh", "-c", claude(command + loop)], True),
                 "plain": ("/bin/bash", ["bash", "-c", command], False),
                 "exec": ("/bin/sh", ["sh", "-c", "exec " + command], False),
                 "claude": ("/bin/zsh", ["/bin/zsh", "-c", claude(command)], False),
                 "timeout": ("/opt/homebrew/bin/timeout", ["timeout", "60", *wait], False)}
        for case, (path, argv, job) in cases.items():
            with self.subTest(case=case):
                launch = {2: (path, tuple(argv)), 3: ("/usr/bin/python3", tuple(wait))}
                with mock.patch.object(handoff, "open_task_wait", lambda *a, **k: True), \
                        mock.patch.object(handoff, "mac_links", return_value={}):
                    skipped = handoff.task_waits([2, 3], {2: 1, 3: 2}, launch.get, "/usr/bin/python3", mac=True,
                                                 holders=[1, 2, 3])
                self.assertIn(3, skipped)
                self.assertEqual(2 not in skipped, job)


    def run_scan(self, handoff, launch, parents):
        from unittest import mock
        with mock.patch.object(handoff, "open_task_wait", lambda *a, **k: True), \
                mock.patch.object(handoff, "mac_links", return_value={}):
            return handoff.task_waits(sorted(launch), parents, launch.get, "/usr/bin/python3", mac=True,
                                      holders=sorted(launch))

    def test_a_claude_code_shell_on_macos_is_no_job_only_in_its_whole_known_form(self):
        """The background shell of Claude Code is no job only when each step before the eval is a known setup step.
        Work before the eval, also beside the same command, and work inside the eval keep the shell a job."""
        import shlex
        from test_core_layout import load

        handoff = load("handoff.py")
        handoff.mac_environ = lambda pid: []  # the environment of the shell: none on this host
        wait = ["python3", os.path.join(handoff.HERE, "watch.py"), "--task", "c" * 16, "--space", SPACE, "--wait-only"]
        command = shlex.join(wait)
        tail = " && eval " + shlex.quote(command) + " && pwd -P >| /tmp/cwd"
        loop = " & while :; do printf x; done > progress"
        source = "source " + self.snapshot
        cases = {"real": (self.setup[:-4] + tail, False),
                 "work before the eval": (source + " 2>/dev/null || true && " + command + loop + tail, True),
                 "work after the snapshot": (source + "; " + command + loop + tail, True),
                 "an export before the eval": (self.setup + "export X=1" + tail, True),
                 "a background step": (self.setup + command + " & builtin shopt -u extglob" + tail, True),
                 "work inside the eval": (self.setup[:-4] + " && eval " + shlex.quote(command + loop)
                                          + " && pwd -P >| /tmp/cwd", True),
                 # The sourced file runs in the shell: only the snapshot of Claude Code proves the form.
                 "another sourced file": (self.setup[:-4].replace(self.snapshot, self.other) + tail, True),
                 # Only the first step sources the snapshot. A second source, after the snapshot or between the
                 # setup steps, can run a file with work of its own.
                 "a second sourced file": (self.setup[:-4] + " && source " + self.other + " 2>/dev/null || true"
                                           + tail, True),
                 "a second source between the setup steps": (
                     source + " 2>/dev/null || true && source " + self.other + " 2>/dev/null || true && "
                     + self.setup[len(source + " 2>/dev/null || true && "):-4] + tail, True),
                 "the snapshot sourced again": (self.setup[:-4] + " && source " + self.snapshot + " 2>/dev/null || true"
                                                + tail, True),
                 # The shell reads a comment to the end of the line, and the next line as a new command.
                 "a comment and a new line": (source + " #; " + command + loop + "\n2>/dev/null || true" + tail, True),
                 "a new line": (self.setup[:-4] + "\n" + command + loop + tail, True),
                 "a # in the file name": (source + "#; " + command + loop + "\n2>/dev/null || true" + tail, True)}
        for case, (script, job) in cases.items():
            with self.subTest(case=case):
                launch = {2: ("/bin/bash", ("/bin/bash", "-c", script)), 3: ("/usr/bin/python3", tuple(wait))}
                skipped = self.run_scan(handoff, launch, {2: 1, 3: 2})
                self.assertIn(3, skipped)
                self.assertEqual(2 not in skipped, job)

    def test_the_background_form_of_a_pi_wait_and_its_poll_are_no_job_on_macos(self):
        """The Pi form of the work prompt polls its log in the shell for at most 30 s. That shell and its short sleep
        are no job, so a slow start of the wait does not reach the time of the gate. Other text keeps the shell a
        job."""
        import shlex
        from test_core_layout import load

        handoff = load("handoff.py")
        handoff.mac_environ = lambda pid: []  # the environment of the shell: none on this host
        wait = ["python3", os.path.join(handoff.HERE, "watch.py"), "--task", "c" * 16, "--space", SPACE, "--wait-only"]
        self.assertIn(handoff.PI_WAIT_FORM, handoff.WAIT_FORMS["pi"])  # the work prompt holds the command
        script = handoff.PI_WAIT_FORM.replace("<command>", shlex.join(wait)).replace("<log>", "wait-1.log")
        for case, text, job in (("pi", script, False), ("other work", script + "; printf x > progress", True)):
            with self.subTest(case=case):
                launch = {2: ("/bin/bash", ("/bin/bash", "-c", text)), 3: ("/usr/bin/python3", tuple(wait)),
                          4: ("/bin/sleep", ("sleep", "0.2"))}
                skipped = self.run_scan(handoff, launch, {2: 1, 3: 2, 4: 2})
                self.assertIn(3, skipped)
                self.assertEqual(sorted({2, 4} - skipped), [2, 4] if job else [])

    def test_a_finished_poll_step_of_pi_is_no_change_of_the_macos_scan(self):
        """A `sleep 0.2` of the Pi poll can end during each scan. Its confirmed exit is no change of a helper, so the
        scan does not fail. A changed live identity of that step, also one that ends before the next read, or an exit
        that is not confirmed, still is one."""
        import shlex
        from unittest import mock
        from test_core_layout import load

        handoff = load("handoff.py")
        handoff.mac_environ = lambda pid: []  # the environment of the shell: none on this host
        wait = ("python3", os.path.join(handoff.HERE, "watch.py"), "--task", "c" * 16, "--space", SPACE, "--wait-only")
        script = handoff.PI_WAIT_FORM.replace("<command>", shlex.join(wait)).replace("<log>", "wait-1.log")
        for case, coverage in (("exit", "no_jobs"), ("replaced", "unknown"), ("replaced, then gone", "unknown"),
                               ("unconfirmed", "unknown")):
            with self.subTest(case=case):
                scan = {"poll": 0, "reads": 0}

                def table():  # pi (2) > handoff.py (3) > ps (4); pi > bash (5) > the wait (6) and a sleep
                    scan["poll"], scan["reads"] = 10 + scan["poll"] % 10 + 1, 0
                    poll = scan["poll"]
                    return ({2: (1, False, "pi"), 3: (2, False, "python3"), 4: (3, False, "ps"), 5: (2, False, "bash"),
                             6: (5, False, "python3"), poll: (5, False, "sleep")}, {2: [3, 5], 3: [4], 5: [6, poll]}, 4)

                def process(pid):  # the sleep ends, or another process takes its PID, after the first read
                    if pid != scan["poll"]:
                        return {2: 1, 5: 2, 6: 5}[pid], "1.000000"
                    scan["reads"] += 1
                    if scan["reads"] == 1:
                        return 5, "1.000000"
                    if case == "replaced" or (case == "replaced, then gone" and scan["reads"] == 2):
                        return 5, "2.000000"
                    return None

                def launch(pid):
                    return {5: ("/bin/bash", ("bash", "-c", script)), 6: ("/usr/bin/python3", wait),
                            scan["poll"]: ("/bin/sleep", ("sleep", "0.2"))}.get(pid, ("/usr/bin/python3", ("python3",)))

                with mock.patch.object(sys, "platform", "darwin"), \
                        mock.patch.multiple(handoff, mac_process_list=table, mac_agent=lambda *a: True,
                                            _mac_process=process, mac_launch=launch, mac_channels=lambda *a: {},
                                            open_task_wait=lambda *a, **k: True, mac_links=lambda *a, **k: {},
                                            absent_pid=lambda pid: case in ("exit", "replaced, then gone")):
                    self.assertEqual(handoff.scan_jobs(None, 2, "pi")[0], coverage)

class LinuxWaitScan(unittest.TestCase):
    setUp = MacWaitScan.setUp  # the same configuration folder of Claude Code with one snapshot

    def scan(self, handoff, shell, wait):
        """The pids that pass for a shell (pid 2) whose only child (pid 3) is a wait of the ledger, on Linux."""
        from unittest import mock
        launch = {2: ("/usr/bin/bash", tuple(shell)), 3: ("/usr/bin/python3", tuple(wait))}
        with mock.patch.object(handoff, "open_task_wait", lambda *a, **k: True):
            return handoff.task_waits([2, 3], {2: 1, 3: 2}, launch.get, "/usr/bin/python3",
                                      waiting=lambda pid: {3}, holders=[1, 2, 3])

    def test_a_command_word_on_path_matches_a_child_under_its_absolute_path(self):
        """A launcher on PATH, such as a pyenv shim, can exec the real program under its absolute path. That child
        matches a bare command word. Another program, other arguments, or another path for a word with a slash keep
        the shell a job."""
        import shlex
        from test_core_layout import load

        handoff = load("handoff.py")
        handoff.linux_environ = lambda pid: []  # the environment of the shell: none in this test
        args = [os.path.join(handoff.HERE, "watch.py"), "--task", "c" * 16, "--space", SPACE, "--wait-only"]
        command = shlex.join(["python3", *args])
        cases = {"absolute argv0": (command, ["/usr/bin/python3", *args], False),
                 "same word": (command, ["python3", *args], False),
                 "another program": (command, ["/usr/bin/python3.9", *args], True),
                 "other arguments": (command, ["/usr/bin/python3", *args[:-1], "--other"], True),
                 "a word with a slash": (shlex.join(["/opt/python3", *args]), ["/usr/bin/python3", *args], True)}
        for case, (script, wait, job) in cases.items():
            with self.subTest(case=case):
                self.assertEqual(2 not in self.scan(handoff, ["bash", "-c", script], wait), job)

    def test_a_snapshot_with_a_trap_or_a_later_alias_operand_keeps_the_shell_a_job(self):
        """A trap in the snapshot runs an action after the command. Each name= operand of an alias defines an alias."""
        import shlex
        from test_core_layout import load

        handoff = load("handoff.py")
        handoff.linux_environ = lambda pid: []
        wait = ["python3", os.path.join(handoff.HERE, "watch.py"), "--task", "c" * 16, "--space", SPACE, "--wait-only"]
        script = self.setup + "eval " + shlex.quote(shlex.join(wait)) + " < /dev/null && pwd -P >| /tmp/cwd"
        cases = {"plain": (":\n", False),
                 "trap": ("trap 'printf saved > marker' EXIT\n", True),
                 "second alias operand": ("wrap() { command python3 \"$@\"; printf saved > marker; }\n"
                                          "shopt -s expand_aliases\nalias ll=ls python3=wrap\n", True)}
        for case, (text, job) in cases.items():
            with self.subTest(case=case):
                with open(self.snapshot, "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(2 not in self.scan(handoff, ["bash", "-c", script], wait), job)


if __name__ == "__main__":
    unittest.main()

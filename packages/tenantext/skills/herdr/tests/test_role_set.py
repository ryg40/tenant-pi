"""Tests for role_set.py (herdr-role-set), the Start helper for a space's role set.

Uses a fake herdr-core / hc executable first on a restricted PATH. Never calls the real hc.
"""
import contextlib
import hashlib
import importlib
import inspect
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
SCRIPT = os.path.join(SCRIPTS, "role_set.py")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import role_set  # noqa: E402
from harness_edition import full_edition, shipped  # noqa: E402

# An agent beside Pi in the coordinator tests: Claude Code in the full edition, Pi in the core, which leaves out a
# pane of a harness outside the edition (role_set.foreign_agent).
OTHER_AGENT = "claude-code" if shipped("claude") else "pi"
MUTATING_VERBS = frozenset({"send", "run", "kill", "label", "rm", "rename", "close", "write", "type", "typed"})


def verb(call):
    """The subcommand of a logged `hc` call (`["<cli>", *args]`): the first argument after the global `--json`."""
    args = call[2:] if call[1:2] == ["--json"] else call[1:]
    return args[0] if args else ""


def parse_opts(rest, value_flags):
    """Parse CLI options regardless of flag order, `--flag=val`, or optional `--`."""
    flags, pos, i = {}, [], 0
    while i < len(rest):
        a = rest[i]
        if a == "--":
            return flags, pos + rest[i + 1:]
        k, eq, v = a.partition("=")
        if eq and k in value_flags: flags.setdefault(k, []).append(v)
        elif a in value_flags and i + 1 < len(rest): flags.setdefault(a, []).append(rest[i + 1]); i += 1
        elif a.startswith("--"): flags[a] = True
        else: pos.append(a)
        i += 1
    return flags, pos


def role_tab(space, role):
    return "tb" + hashlib.md5(f"{space}:{role}".encode()).hexdigest()


FAKE_HC = '''#!{python}
import json, os, sys, time
{parse_opts_src}
args = sys.argv[1:]
with open(os.environ["FAKE_HC_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps([os.path.basename(sys.argv[0])] + args) + "\\n")
sp = os.environ["FAKE_HC_STATE"]
with open(sp, encoding="utf-8") as f: state = json.load(f)
if args[:1] == ["--json"]: args = args[1:]
terms, muts, sub = state.get("terminals", {{}}), state.get("mutations", {{}}), (args[0] if args else "")
def reply(obj, code=0): print(json.dumps(obj)); sys.exit(code)
def log_typed(target, text, method):
    # Text that reached the input of `target`, as ["<cli>", "typed", <terminal>, <text>, "hc type" | "viewer"].
    with open(os.environ["FAKE_HC_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps([os.path.basename(sys.argv[0]), "typed", target, text, method]) + "\\n")
if sub == "type":
    # `hc type`: `cli_no_type` is an hc with no subcommand type, which refuses each `hc type` call, `--help` too, with
    # usage (exit 2) before it reaches the core. `type_errors` gives a refusal [kind, exit] for a terminal; a type
    # patch changes the terminal after the last read of the helper. The conditions are checked as the core checks
    # them, then the text goes in.
    if state.get("cli_no_type"): reply({{"error": {{"kind": "usage"}}}}, 2)
    fl, pos = parse_opts(args[1:], {{"--if", "--if-app", "--if-record"}})
    rec = terms.get(pos[0] if pos else "")
    if rec is None: reply({{"error": {{"kind": "not_found"}}}}, 3)
    if pos[0] in state.get("type_errors", {{}}):
        err = state["type_errors"][pos[0]]
        reply({{"error": {{"kind": err[0]}}}}, err[1])
    rec.update(state.get("type_patches", {{}}).get(pos[0]) or {{}})
    status, records = rec.get("status") or {{}}, rec.get("records") or {{}}
    if (any(status.get("state") != v for v in fl.get("--if", [])) or any(status.get("app") != v for v in fl.get("--if-app", []))
            or any((records.get(r.partition("=")[0]) or {{}}).get("title") != r.partition("=")[2] for r in fl.get("--if-record", []))):
        reply({{"error": {{"kind": "status_mismatch"}}}}, 10)
    log_typed(pos[0], pos[1], "hc type")
    reply({{"status": status.get("state"), "turn": 1, "held_ms": 0, "hold_reason": None}})
if sub == "ls" and "ls_reply" in state:
    reply(state["ls_reply"])
if sub == "ls":
    fl, _ = parse_opts(args[1:], {{"--label"}})
    want = [p.split("=", 1) for p in fl.get("--label", []) if "=" in p]
    reply({{"terminals": [{{"address": a}} for a, r in terms.items()
            if r.get("state") == "live" and all((r.get("labels") or {{}}).get(k) == v for k, v in want)]}})
if sub == "run":
    if state.get("run_fails"): reply({{"error": {{"kind": "failed"}}}}, 1)
    import subprocess
    subprocess.Popen(args[args.index("--") + 1:], env=dict(os.environ, HC_TERMINAL_ID="t90"), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    reply({{"address": "t90", "state": "live"}})
if sub == "connect":
    # The API over stdin and stdout: the hello line, then frames [channel u32][kind u8][length u32][payload].
    # The hello names the feature type_draft of `hc type`.
    # A terminal.get takes the next mutation as `hc get` does; a stage patch of the terminal changes it right before
    # that read only. Each data frame of an attach stream is logged as typed text with the method "viewer".
    # A terminal.read gives a screen like Claude Code: an old handoff command in the history, then the input box
    # between two rules, wrapped at 38 columns. The input holds `input` of the screens state and the typed text of
    # the log, by either method (none with `no_echo`). A `text` of the screens state is the whole screen instead;
    # `complete` is the flag of the reply (default true).
    import struct, textwrap
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    inp.readline()
    out.write(b'{{"id":0,"jsonrpc":"2.0","result":{{"features":["framed","attach","type_draft"]}}}}\\n'); out.flush()
    def frame(ch, kind, payload): out.write(struct.pack("<IBI", ch, kind, len(payload)) + payload); out.flush()
    attached = None
    def screen(target):
        scr = state.get("screens", {{}}).get(target) or {{}}
        if "text" in scr: return scr["text"]
        with open(os.environ["FAKE_HC_LOG"], encoding="utf-8") as f:
            typed = "".join(c[3] for c in map(json.loads, f) if c[1:3] == ["typed", target])
        shown = scr.get("input", "") + ("" if scr.get("no_echo") else typed)
        box = textwrap.wrap(shown, 38) or [""]
        return "\\n".join(["\u276f /tenantext:handoff_coordinator claude claude-opus-5-6 max", "\u23fa The handoff failed.",
                          "\u2500" * 40, *[("\u276f " if i == 0 else "  ") + row for i, row in enumerate(box)],
                          "\u2500" * 40, "  claude-opus-5-6 \u00b7 idle"])
    while True:
        head = inp.read(9)
        if len(head) < 9: sys.exit(0)
        ch, kind, size = struct.unpack("<IBI", head)
        payload = inp.read(size)
        if ch == 0:
            msg = json.loads(payload)
            target = msg["params"]["terminal"]
            rec = terms.get(target)
            if rec is None:
                frame(0, 0, json.dumps({{"id": msg["id"], "error": {{"code": -32000, "message": "not_found", "data": {{"kind": "not_found"}}}}}}).encode())
            elif msg["method"] == "terminal.get":
                rec.update(state.get("stage_patches", {{}}).get(target) or {{}})
                snap = json.loads(json.dumps(rec))
                if muts.get(target):
                    patch = muts[target].pop(0)
                    if patch is not None: rec.update(patch)
                    with open(sp, "w", encoding="utf-8") as f: json.dump(state, f)
                frame(0, 0, json.dumps({{"id": msg["id"], "result": snap}}).encode())
            elif msg["method"] == "terminal.read":
                complete = (state.get("screens", {{}}).get(target) or {{}}).get("complete", True)
                frame(0, 0, json.dumps({{"id": msg["id"], "result": {{"text": screen(target), "complete": complete, "how": "screen"}}}}).encode())
            elif msg["method"] == "terminal.attach":
                attached = target
                frame(1, 0, b"first paint")
                frame(0, 0, json.dumps({{"id": msg["id"], "result": {{"channel": 1}}}}).encode())
        elif ch == 1 and kind == 0:
            log_typed(attached, payload.decode(), "viewer")
fl, pos = parse_opts(args[1:], {{"--if", "--timeout"}} if sub == "send" else set())
rec = terms.get(pos[0] if pos else "")
if sub == "get" and pos == ["t90"] and os.environ.get("HC_TERMINAL_ID") == "t90":
    reply({{"address": "t90", "state": "live", "pid": os.getppid()}})
if sub in ("get", "send") and rec is None: reply({{"error": {{"kind": "not_found"}}}}, 3)
if sub == "get":
    snap = json.loads(json.dumps(rec))
    if muts.get(pos[0]):
        patch = muts[pos[0]].pop(0)
        if patch is not None: rec.update(patch)
        with open(sp, "w", encoding="utf-8") as f: json.dump(state, f)
    reply(snap)
if sub == "read":
    reply({{"text": (state.get("screens", {{}}).get(pos[0]) or {{}}).get("text", ""), "complete": True}})
if sub == "send":
    time.sleep(state.get("send_delay", 0))
    if pos[0] in state.get("send_errors", {{}}):
        err = state["send_errors"][pos[0]]
        reply({{"error": {{"kind": err[0]}}}}, err[1])
    if "--if" in fl and (rec.get("status") or {{}}).get("state") != fl["--if"][-1]:
        reply({{"error": {{"kind": "status_mismatch"}}}}, 10)
    if "panel_after" in state:
        state.setdefault("screens", {{}})[pos[0]] = {{"text": state["panel_after"]}}
        with open(sp, "w", encoding="utf-8") as f: json.dump(state, f)
    started = None if pos[0] in state.get("null_started", []) else pos[0] not in state.get("no_turn", [])
    reply({{"started": started, "terminal": pos[0]}})
if sub == "label":
    if rec is None: reply({{"error": {{"kind": "not_found"}}}}, 3)
    if pos[0] in state.get("label_errors", []): reply({{"error": {{"kind": "failed"}}}}, 1)
    labels = rec.setdefault("labels", {{}})
    for kv in pos[1:]:
        k, _, v = kv.partition("=")
        if v: labels[k] = v
        else: labels.pop(k, None)
    with open(sp, "w", encoding="utf-8") as f: json.dump(state, f)
    reply({{"terminal": pos[0]}})
reply({{"error": {{"kind": "unsupported", "message": sub}}}}, 1)
'''


FAKE_PI = '''#!{python}
import os, sys
with open(os.environ["FAKE_PI_LOG"], "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:2] != ["--list-models"]:
    sys.exit(3)
with open(os.environ["FAKE_PI_LISTING"], encoding="utf-8") as f:
    sys.stdout.write(f.read())
'''

FAKE_AGY = '''#!{python}
import os, sys
if sys.argv[1:2] == ["models"]:
    for slug in os.environ.get("FAKE_AGY_MODELS", "gemini-4-neon-xhigh").split(","):
        print(slug + "\\tlisted")
    sys.exit(0)
sys.exit(3)
'''

PI_HEADER = "provider        model             context  max-out  thinking  images\n"


class RoleSetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="herdr-role-set-test-")
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.home, self.state_dir, self.bin_dir, self.work_cwd = [os.path.join(self.root, d) for d in ("home", "state", "bin", "work")]
        for d in (self.home, self.state_dir, self.bin_dir, self.work_cwd):
            os.makedirs(d, exist_ok=True)
        core_bin = os.path.join(self.bin_dir, "herdr-core")
        with open(core_bin, "w", encoding="utf-8") as f:
            f.write(FAKE_HC.format(python=sys.executable, parse_opts_src=inspect.getsource(parse_opts)))
        os.chmod(core_bin, 0o700)
        os.symlink(core_bin, os.path.join(self.bin_dir, "hc"))
        pi_bin = os.path.join(self.bin_dir, "pi")
        with open(pi_bin, "w", encoding="utf-8") as f:
            f.write(FAKE_PI.format(python=sys.executable))
        os.chmod(pi_bin, 0o700)
        agy_bin = os.path.join(self.bin_dir, "agy")
        with open(agy_bin, "w", encoding="utf-8") as f:
            f.write(FAKE_AGY.format(python=sys.executable))
        os.chmod(agy_bin, 0o700)
        self.pi_listing, self.pi_log = os.path.join(self.root, "pi-listing.txt"), os.path.join(self.root, "pi-log.txt")
        self.write_listing([])
        self.log_path, self.state_path = os.path.join(self.root, "hc-log.jsonl"), os.path.join(self.root, "hc-state.json")
        self.env = {"PATH": self.bin_dir + os.pathsep + "/usr/bin:/bin", "HOME": self.home, "SHELL": "/bin/sh",
                    "XDG_CONFIG_HOME": os.path.join(self.root, "config"), "HERDR_SKILL_STATE_DIR": self.state_dir,
                    "HERDR_SKILL_RESOURCES": os.path.join(self.root, "no-machine-file.json"),
                    "FAKE_HC_LOG": self.log_path, "FAKE_HC_STATE": self.state_path,
                    "FAKE_PI_LISTING": self.pi_listing, "FAKE_PI_LOG": self.pi_log}
        self.write_state({})

    def test_retired_coordinator_is_not_an_empty_shell(self):
        shell = self.term("t1", "tab", fg_pid=4242)
        self.assertIsNone(role_set.empty_shell_reason(shell, record=None))
        shell["labels"]["skill.role"] = role_set._common.RETIRED_ROLE
        self.assertIsNotNone(role_set.empty_shell_reason(shell, record=None))

    def term(self, addr, tab, *, space="sp-demo", app=None, status_state=None, role=None, pid=4242, fg_pid=None, fg_name="bash", name=None, where="demo / 1"):
        labels = {"herdr.space": space, "herdr.tab": tab, **({"where": where} if where is not None else {}), **({"skill.role": role} if role else {})}
        fg = {"pid": pid if fg_pid is None else fg_pid, "cwd": self.work_cwd, **({"name": fg_name} if fg_name is not None else {})}
        rec = {"address": addr, "state": "live", "cwd": self.work_cwd, "pid": pid, "created_ms": (time.time() - 60) * 1000,
               "cols": 120, "rows": 40, "labels": labels, "foreground": fg, "status": {k: v for k, v in (("app", app), ("state", status_state)) if v is not None}}
        return dict(rec, name=name) if name else rec

    def write_listing(self, rows):
        with open(self.pi_listing, "w", encoding="utf-8") as f:
            f.write(PI_HEADER + "".join(f"{p}  {m}  200K  32K  yes  no\n" for p, m in rows))

    def write_state(self, terminals, *, mutations=None, send_errors=None, send_delay=0, run_fails=False, stage_patches=None,
                    screens=None, type_errors=None, type_patches=None, cli_no_type=False):
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump({"terminals": terminals, "mutations": mutations or {}, "send_errors": send_errors or {},
                       "send_delay": send_delay, "run_fails": run_fails, "stage_patches": stage_patches or {},
                       "screens": screens or {}, "type_errors": type_errors or {}, "type_patches": type_patches or {},
                       "cli_no_type": cli_no_type}, f)

    def wait_result(self, path, limit=30):
        """The JSON of the result file of a detached notice send, polled until it appears (at most `limit` s)."""
        end = time.monotonic() + limit
        while not os.path.exists(path):
            self.assertLess(time.monotonic(), end, f"no result file after {limit} s")
            time.sleep(0.05)
        with open(path, encoding="utf-8") as f: return json.load(f)

    def calls(self):
        with open(self.log_path, encoding="utf-8") as f: return [json.loads(line) for line in f if line.strip()]

    def sends(self):
        return [(fl, pos[0] if pos else None, pos[1] if len(pos) > 1 else "")
                for c in self.calls() if len(c) > 1 and c[1] == "send" for fl, pos in (parse_opts(c[2:], {"--if", "--timeout"}),)]

    def typed(self, method=None):
        """(terminal, text) of each text that reached an input: by `hc type`, or by a data frame of an attach stream of
        `hc connect` (method "viewer"). With `method`, only the texts of that method."""
        return [(c[2], c[3]) for c in self.calls() if len(c) > 4 and c[1] == "typed" and method in (None, c[4])]

    def type_calls(self):
        """The arguments of each `hc type` call."""
        return [c[1:] for c in self.calls() if verb(c) == "type"]

    def delivered(self):
        """Each `hc send` and each staged text of the run."""
        return self.sends() + self.typed()

    def assert_staged(self, terminal, words):
        """The run typed one copy of a text with these words into `terminal` only, with no key that submits it and no
        `hc send`."""
        typed = self.typed()
        self.assertEqual({t for t, _ in typed}, {terminal}, typed)
        text = "".join(part for _, part in typed)
        self.assertEqual(text.split(), words)
        self.assertFalse(any(ch in text for ch in "\r\n\x1b"), typed)
        self.assertEqual([c for c in self.calls() if len(c) > 1 and c[1] in ("send", "keys")], [])

    def run_raw(self, raw_args):
        with open(self.log_path, "w", encoding="utf-8"): pass
        return subprocess.run([sys.executable, SCRIPT, *raw_args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)

    def run_helper(self, payload, *, dry_run=False):
        return self.run_raw(["--set", json.dumps(payload)] + (["--dry-run"] if dry_run else []))

    def run_inprocess(self, payload, *patches):
        with open(self.log_path, "w", encoding="utf-8"): pass
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.ExitStack() as stack:
            for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                        mock.patch.object(role_set.spawn, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "MACHINE_CATALOG", self.env["HERDR_SKILL_RESOURCES"]),
                        *patches, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
                stack.enter_context(ctx)
            try: role_set.main(["--set", json.dumps(payload)])
            except SystemExit as exc: code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def assert_no_mutation(self):
        self.assertEqual([c for c in self.calls() if verb(c) in MUTATING_VERBS], [])

    def assert_bad_input(self, proc):
        lines = proc.stdout.strip().splitlines()
        self.assertEqual((proc.returncode, len(lines)), (2, 1), proc.stdout + proc.stderr)
        out = json.loads(lines[0])
        self.assertTrue((out.get("version"), out.get("ok")) == (1, False) and "done" not in out and isinstance(out.get("error"), str) and out["error"])
        self.assertEqual(self.calls(), [])

    def assert_real_stdout(self, stdout_text):
        lines = [json.loads(line) for line in stdout_text.strip().splitlines()]
        self.assertTrue(lines, stdout_text)
        for line in lines[:-1]:
            self.assertTrue((line.get("version"), line.get("ok")) == (1, True)
                            and line.get("action") in ("launch", "handoff_staged", "role_models") and isinstance(line.get("terminal"), str) and line["terminal"])
        # The final line of a real run has `times`: whole milliseconds per step, plus the coordinator status.
        last = dict(lines[-1])
        times = last.pop("times", None)
        self.assertIsInstance(times, dict, stdout_text)
        last.pop("handoff_command", None)  # test_handoff_command_is_in_the_answer_... has the cases of this field.
        self.assertTrue(all(type(v) is int and v >= 0 for k, v in times.items() if k != "coordinator_status")
                        and type(times.get("total")) is int, times)
        return lines[:-1], last

    def assert_action_fail(self, code, stdout_text, done):
        self.assertEqual(code, 1, stdout_text)
        actions, last = self.assert_real_stdout(stdout_text)
        self.assertTrue((last.get("version"), last.get("ok"), last.get("done")) == (1, False, done) and isinstance(last.get("error"), str) and last["error"])
        return actions, last

    def record_file(self, addr):
        return os.path.join(self.state_dir, "panes", f"{addr}.json")

    def record(self, addr):
        """The pane record of `addr` through the record functions of _common, or None."""
        with mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir):
            return role_set.spawn._common.read_record(addr)

    def put_record(self, addr, data):
        with mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir):
            role_set.spawn._common.write_record(addr, data)

    def write_coordinator_record(self, addr, space):
        self.put_record(addr, {"pane_id": addr, "role": "coordinator", "workspace_id": space, "backend": "herdr-core",
                               "created_at_epoch": time.time()})

    def coordinator_space(self, tab="tb-main"):
        """t1 (older) and t2 (newer) agents and a newest shell in `tab`, an old coordinator t3 in another tab,
        and a coordinator t4 of another space."""
        t1, t2 = self.term("t1", tab, app=OTHER_AGENT), self.term("t2", tab, app="pi")
        t1["created_ms"] -= 30000
        shell = self.term("t5", tab)
        shell["created_ms"] += 30000
        t3 = self.term("t3", "tb-old", app=OTHER_AGENT, role="coordinator")
        t4 = self.term("t4", tab, space="sp-other", app=OTHER_AGENT, role="coordinator")
        self.write_state({"t1": t1, "t2": t2, "t3": t3, "t4": t4, "t5": shell})
        for addr, space in (("t3", "sp-demo"), ("t4", "sp-other")):
            self.write_coordinator_record(addr, space)

    def labels_now(self):
        with open(self.state_path, encoding="utf-8") as f:
            return {a: r.get("labels", {}).get("skill.role") for a, r in json.load(f)["terminals"].items()}

    def label_calls(self):
        return [c[2:] for c in self.calls() if len(c) > 1 and c[1] == "label"]

    def test_coordinator_flags_newest_agent_and_clears_other_coordinators(self):
        self.coordinator_space()
        proc = self.run_raw(["--coordinator", "sp-demo", "tb-main"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"version": 1, "ok": True, "space": "sp-demo", "tab": "tb-main",
                                                    "coordinator": "t2", "cleared": ["t3"], "changed": True,
                                                    "dry_run": False})
        self.assertEqual(self.label_calls(), [["t2", "skill.role=coordinator"], ["t3", "skill.role="]])
        self.assertEqual(self.labels_now(), {"t1": None, "t2": "coordinator", "t3": None, "t4": "coordinator", "t5": None})
        rec = self.record("t2")
        self.assertEqual((rec["role"], rec["workspace_id"], rec["backend"], rec["pane_id"]),
                         ("coordinator", "sp-demo", "herdr-core", "t2"))
        self.assertIsNone(self.record("t3"))
        self.assertEqual(self.record("t4")["workspace_id"], "sp-other")
        with self.subTest(case="second run"):
            proc = self.run_raw(["--coordinator", "sp-demo", "tb-main"])
            out = json.loads(proc.stdout)
            self.assertEqual((proc.returncode, out["coordinator"], out["cleared"], out["changed"]), (0, "t2", [], False))
            self.assertEqual(self.label_calls(), [])

    def test_coordinator_never_flags_or_changes_task_role_terminals(self):
        tab = "tb-main"
        labelled = self.term("t6", tab, app="claude-code", role="worker")
        named = self.term("t7", tab, app="pi", name="demo-reviewer-1")
        for only in (labelled, named):
            with self.subTest(only=only["address"]):
                self.write_state({only["address"]: only})
                proc = self.run_raw(["--coordinator", "sp-demo", tab])
                out = json.loads(proc.stdout)
                self.assertEqual((proc.returncode, out["coordinator"], out["cleared"], out["changed"]), (0, None, [], False))
                self.assert_no_mutation()
        retired_role = role_set._common.RETIRED_ROLE
        with self.subTest(case="retired coordinator never selected or displaces active coordinator"):
            retired = self.term("t9", tab, app="antigravity", role=retired_role)
            active = self.term("t10", "tb-other", app="claude-code", role="coordinator")
            self.write_state({"t9": retired, "t10": active})
            self.write_coordinator_record("t10", "sp-demo")
            proc = self.run_raw(["--coordinator", "sp-demo", tab])
            out = json.loads(proc.stdout)
            self.assertEqual((proc.returncode, out["coordinator"], out["cleared"], out["changed"]), (0, None, [], False))
            self.assert_no_mutation()
            self.assertEqual(self.labels_now(), {"t9": retired_role, "t10": "coordinator"})
            self.assertEqual(self.record("t10")["role"], "coordinator")
        with self.subTest(case="beside an older agent"):
            older = self.term("t8", tab, app=OTHER_AGENT)
            older["created_ms"] -= 30000
            retired = self.term("t9", tab, app="antigravity", role=retired_role)
            self.write_state({"t6": labelled, "t7": named, "t8": older, "t9": retired})
            proc = self.run_raw(["--coordinator", "sp-demo", tab])
            self.assertEqual(json.loads(proc.stdout)["coordinator"], "t8", proc.stdout + proc.stderr)
            self.assertEqual(self.label_calls(), [["t8", "skill.role=coordinator"]])
            self.assertEqual(self.labels_now(), {"t6": "worker", "t7": None, "t8": "coordinator", "t9": retired_role})

    def test_coordinator_dry_run_changes_nothing(self):
        self.coordinator_space()
        proc = self.run_raw(["--coordinator", "sp-demo", "tb-main", "--dry-run"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual((out["coordinator"], out["cleared"], out["changed"], out["dry_run"]), ("t2", ["t3"], True, True))
        self.assert_no_mutation()
        self.assertIsNone(self.record("t2"))
        self.assertEqual(self.record("t3")["role"], "coordinator")

    def test_coordinator_keeps_the_chosen_pane_with_duplicate_rows(self):
        self.write_state({"t1": self.term("t1", "tb-main", app="pi", role="coordinator")})
        self.write_coordinator_record("t1", "sp-demo")
        with open(self.state_path, encoding="utf-8") as f:
            state = json.load(f)
        state["ls_reply"] = {"terminals": [{"address": "t1"}, {"address": "t1"}]}
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        proc = self.run_raw(["--coordinator", "sp-demo", "tb-main"])
        out = json.loads(proc.stdout)
        self.assertEqual((proc.returncode, out["coordinator"], out["cleared"]), (0, "t1", []), proc.stdout + proc.stderr)
        self.assertEqual(self.labels_now(), {"t1": "coordinator"})
        self.assertEqual(self.record("t1")["role"], "coordinator")

    def test_coordinator_skips_a_shell_with_an_old_agent_record(self):
        old = self.term("t1", "tb-old", app="claude-code", role="coordinator")
        shell = self.term("t2", "tb-main")
        self.write_state({"t1": old, "t2": shell})
        self.write_coordinator_record("t1", "sp-demo")
        self.put_record("t2", {"pane_id": "t2", "harness": "pi", "session": "primary", "self": True,
                               "backend": "herdr-core", "created_at_epoch": time.time()})
        proc = self.run_raw(["--coordinator", "sp-demo", "tb-main"])
        out = json.loads(proc.stdout)
        self.assertEqual((proc.returncode, out["coordinator"], out["cleared"], out["changed"]), (0, None, [], False),
                         proc.stdout + proc.stderr)
        self.assert_no_mutation()
        self.assertEqual(self.labels_now(), {"t1": "coordinator", "t2": None})
        self.assertEqual(self.record("t1")["role"], "coordinator")

    def test_coordinator_failure_after_the_label_keeps_the_fields(self):
        for case, labeled, want_changed in (("clear label fails", False, True), ("identical label, record write fails", True, False)):
            with self.subTest(case=case):
                self.setUp()  # a fresh state folder for each case
                self.coordinator_space()
                with open(self.state_path, encoding="utf-8") as f:
                    state = json.load(f)
                if labeled:  # the record path is a directory, so the record write fails
                    state["terminals"]["t2"]["labels"]["skill.role"] = "coordinator"
                    os.makedirs(self.record_file("t2"), exist_ok=True)
                else:
                    state["label_errors"] = ["t3"]
                with open(self.state_path, "w", encoding="utf-8") as f:
                    json.dump(state, f)
                proc = self.run_raw(["--coordinator", "sp-demo", "tb-main"])
                last = json.loads(proc.stdout.strip().splitlines()[-1])
                self.assertEqual((proc.returncode, last["ok"], last["coordinator"], last["flagged"], last["cleared"], last["changed"]),
                                 (1, False, "t2", True, [], want_changed), proc.stdout + proc.stderr)

    def write_claude_transcript(self, pid, sid, inp=0, cache_r=0, cache_c=0):
        sdir, pdir = os.path.join(self.home, ".claude", "sessions"), os.path.join(self.home, ".claude", "projects", "-work-demo")
        os.makedirs(sdir, exist_ok=True); os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(sdir, f"{pid}.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": pid, "sessionId": sid, "cwd": self.work_cwd}, f)
        with open(os.path.join(pdir, f"{sid}.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "usage": {
                "input_tokens": inp, "cache_read_input_tokens": cache_r, "cache_creation_input_tokens": cache_c}}}) + "\n")

    def test_unknown_label_or_version_exits_2_with_no_action(self):
        space = "sp-demo"
        self.write_state({"t12": self.term("t12", role_tab(space, "worker"))})
        valid = json.dumps({"version": 1, "space": space, "roles": {}})
        for label, item in (
            ("unknown version", {"version": 2, "space": space, "roles": {}}),
            ("bool version", {"version": True, "space": space, "roles": {}}),
            ("missing space", {"version": 1, "roles": {}}),
            ("empty space", {"version": 1, "space": "", "roles": {}}),
            ("space whitespace", {"version": 1, "space": "sp demo", "roles": {}}),
            ("space control char", {"version": 1, "space": "sp\x07demo", "roles": {}}),
            ("space lone surrogate", ["--set", '{"version":1,"space":"sp\\ud800","roles":{}}']),
            ("unknown role", {"version": 1, "space": space, "roles": {"scout": {"model": "codex/luna"}}}),
            ("unknown model", {"version": 1, "space": space, "roles": {"worker": {"model": "vendor/unknown"}}}),
            ("role-specific model", {"version": 1, "space": space, "roles": {"researcher": {"model": "claude/opus"}}}),
            ("provider effort", {"version": 1, "space": space, "roles": {"worker": {"model": "claude/opus", "thinking": "minimal"}}}),
            ("astra off", {"version": 1, "space": space, "roles": {"worker": {"model": "codex/astra", "thinking": "off"}}}),
            ("astra minimal", {"version": 1, "space": space, "roles": {"worker": {"model": "codex/astra", "thinking": "minimal"}}}),
            ("repeated dry-run", ["--set", valid, "--dry-run", "--dry-run"]),
            ("equals set form", [f"--set={valid}"]),
        ):
            with self.subTest(case=label):
                self.assert_bad_input(self.run_raw(["--set", json.dumps(item)] if isinstance(item, dict) else item))

    def test_codex_astra_is_gpt_6_3_astra_without_off_or_minimal(self):
        # Pi 1.12.0 catalogs gpt-6.3-astra with off null and minimal mapped to low; the rail offers neither.
        self.assertEqual(role_set.map_label("codex/astra", "low"), ("pi", "openai-codex/gpt-6.3-astra", "low"))
        self.assertEqual(role_set.thinking_levels_for("codex/astra"), ("low", "medium", "high", "xhigh", "max"))
        self.assertEqual(role_set.thinking_levels_for("codex/sol"), role_set.PROVIDER_THINKING["codex"])

    def test_models_lists_the_copilot_ids_of_the_edition(self):
        self.write_listing([("openai-codex", "gpt-6-sol"), ("github-copilot", "gpt-6-sol"), ("github-copilot", "claude-opus-5.5"),
                            ("github-copilot", "grok-4.7"), ("anthropic", "claude-opus-5-6")])
        proc = self.run_raw(["--models"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        out = json.loads(proc.stdout.strip())
        # The full edition leaves the claude- IDs of Copilot out; the core, which has no Claude Code, keeps them.
        copilot = ["copilot/gpt-6-sol", "copilot/grok-4.7"] if shipped("claude") else [
            "copilot/gpt-6-sol", "copilot/claude-opus-5.5", "copilot/grok-4.7"]
        self.assertEqual((out["version"], out["ok"], out["providers"]["copilot"]["models"]), (1, True, copilot))
        self.assertEqual(self.calls(), [])
        with self.subTest(case="retired astra ids"):
            self.write_listing([("github-copilot", "gpt-6-astra"), ("github-copilot", "gpt-6.2-astra"),
                                ("github-copilot", "gpt-6.3-astra"), ("github-copilot", "gpt-6.2-sol")])
            proc = self.run_raw(["--models"])
            out = json.loads(proc.stdout.strip())
            self.assertEqual((proc.returncode, out["providers"]["copilot"]["models"]),
                             (0, ["copilot/gpt-6.3-astra", "copilot/gpt-6.2-sol"]))
        with self.subTest(case="no github-copilot line"):
            self.write_listing([("openai-codex", "gpt-6-sol")])
            proc = self.run_raw(["--models"])
            out = json.loads(proc.stdout.strip())
            self.assertEqual((proc.returncode, out["ok"], out["providers"]["copilot"]["models"]), (0, True, []))

    def test_copilot_key_not_in_listing_refuses_whole_set(self):
        space, wtab = "sp-demo", role_tab("sp-demo", "worker")
        self.write_listing([("github-copilot", "gpt-6-sol"), ("github-copilot", "claude-opus-5.5")])
        self.write_state({"t12": self.term("t12", wtab), "t13": self.term("t13", role_tab(space, "reviewer"))})
        for model in ("copilot/gpt-9-none", "copilot/claude-opus-5.5"):
            with self.subTest(model=model):
                payload = {"version": 1, "space": space, "roles": {"worker": {"model": "claude/opus"},
                                                                   "reviewer": {"model": model}}}
                with mock.patch.object(role_set.spawn, "resolve") as resolve:
                    code, out, _ = self.run_inprocess(payload)
                self.assertEqual((code, resolve.call_count, self.calls()), (2, 0, []))
                self.assertFalse(json.loads(out.strip())["ok"])

    def test_codex_sol_maps_to_native_pi_model(self):
        harness, model, thinking = role_set.map_label("codex/sol")
        self.assertEqual((harness, model, thinking), ("pi", role_set.CODEX_MODELS["codex/sol"], None))
        self.assertEqual(model.split("/", 1)[0], "openai-codex")

    def test_google_neon_maps_to_pi_google_ai_ultra_model(self):
        self.assertEqual(role_set.map_label("google/neon", "low"), ("pi", "google-ai-ultra/gemini-4-neon", "low"))

    def test_agy_claude_labels_map_to_expected_slugs(self):
        self.assertEqual(role_set.map_label("agy/opus"), ("agy", "claude-opus-5-5-medium", None))
        self.assertEqual(role_set.map_label("agy/opus", "low"), ("agy", "claude-opus-5-5-low", "low"))
        self.assertEqual(role_set.map_label("agy/sonnet"), ("agy", "claude-sonnet-5-5-high", None))
        self.assertEqual(role_set.map_label("agy/sonnet", "medium"), ("agy", "claude-sonnet-5-5-medium", "medium"))

    def test_agy_claude_labels_refuse_xhigh(self):
        space = "sp-demo"
        self.write_state({"t12": self.term("t12", role_tab(space, "worker"))})
        for role, model, thinking in (
            ("worker", "agy/opus", "xhigh"),
            ("worker", "agy/opus", "max"),
            ("researcher", "agy/sonnet", "xhigh"),
            ("reviewer", "agy/sonnet", "max"),
        ):
            with self.subTest(role=role, model=model, thinking=thinking):
                payload = {"version": 1, "space": space, "roles": {role: {"model": model, "thinking": thinking}}}
                self.assert_bad_input(self.run_raw(["--set", json.dumps(payload)]))

    def test_copilot_key_spawns_github_copilot_model_on_pi(self):
        space, wtab = "sp-demo", role_tab("sp-demo", "worker")
        self.write_listing([("github-copilot", "gpt-6-sol"), ("github-copilot", "grok-4.7")])
        self.write_state({"t12": self.term("t12", wtab)})
        payload = {"version": 1, "space": space, "roles": {"worker": {"model": "copilot/grok-4.7", "thinking": "max"}}}
        with mock.patch.object(role_set.spawn, "resolve", wraps=role_set.spawn.resolve) as resolve:
            code, out, err = self.run_inprocess(payload)
        self.assertEqual(code, 0, out + err)
        self.assertEqual([(c.args[0]["harness"], c.args[0]["model"], c.args[0]["thinking"]) for c in resolve.call_args_list],
                         [("pi", "github-copilot/grok-4.7", "max")])
        self.assertEqual(len(self.sends()), 1)

    @full_edition
    def test_dry_run_sends_nothing_and_changes_no_terminal(self):
        space = "sp-demo"
        self.write_claude_transcript(4100, "sess-coord-dry", 10000, 200000, 4000)
        self.write_state({
            "t10": self.term("t10", "tb-coord", app="claude-code", status_state="idle", role="coordinator", pid=4100, fg_name="claude", name="demo-coordinator-1"),
            "t12": self.term("t12", role_tab(space, "worker")), "t14": self.term("t14", role_tab(space, "scout")),
            "t13": self.term("t13", role_tab(space, "reviewer")), "t15": self.term("t15", "tb-user"),
        })
        proc = self.run_helper({"version": 1, "space": space, "roles": {
            "coordinator": {"model": "claude/opus", "thinking": "max"},
            "researcher": {"model": "codex/luna"}, "worker": {"model": "agy/neon", "thinking": "xhigh"}}}, dry_run=True)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual((proc.returncode, len(lines)), (0, 1), proc.stdout + proc.stderr)
        out = json.loads(lines[0])
        self.assertEqual((out["version"], out["ok"], out["space"], out["coordinator_tokens"], out["handoff"]), (1, True, space, 214000, True))
        self.assertTrue(isinstance(out.get("preview"), str) and 0 < len(out["preview"]) <= 120)
        self.assertEqual({x["terminal"]: x for x in out["launch"]}, {
            "t12": {"terminal": "t12", "role": "worker", "model": "agy/neon", "thinking": "xhigh"},
            "t14": {"terminal": "t14", "role": "scout", "model": "codex/luna"}})
        skipped = {s["terminal"]: s for s in out["skip"]}
        self.assertTrue(skipped["t13"]["role"] == "reviewer" and isinstance(skipped["t13"]["reason"], str) and bool(skipped["t13"]["reason"].strip()))
        self.assertTrue(skipped["t15"]["role"] is None and isinstance(skipped["t15"]["reason"], str) and bool(skipped["t15"]["reason"].strip()))
        self.assert_no_mutation()

        with self.subTest(case="opaque empty space exits 0"):
            empty_space = "sp_empty:1/" + "a" * 130
            ep = {"version": 1, "space": empty_space, "roles": {"worker": {"model": "claude/opus"}}}
            dry = self.run_helper(ep, dry_run=True)
            self.assert_no_mutation()
            d = json.loads(dry.stdout.strip())
            self.assertEqual((dry.returncode, d["space"], d["launch"], d["skip"], d["handoff"], d["coordinator_tokens"]), (0, empty_space, [], [], False, None))
            real = self.run_helper(ep)
            self.assert_no_mutation()
            self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout)), (0, ([], {"version": 1, "ok": True, "done": 0})))

    @full_edition
    def test_terminal_with_an_agent_never_gets_a_launch(self):
        space, wtab = "sp-demo", role_tab("sp-demo", "worker")
        pdir = os.path.join(self.state_dir, "panes")
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "t27.json"), "w", encoding="utf-8") as f:
            json.dump({"pane_id": "t27", "name": "demo-worker-1", "role": "worker", "harness": "claude",
                       "backend": "herdr-core", "created_at_epoch": time.time() - 30}, f)
        self.write_state({
            "t20": self.term("t20", wtab, app="claude-code", pid=4200, fg_pid=4200, fg_name="bash"),
            "t21": self.term("t21", "tb-user", pid=4210), "t22": self.term("t22", wtab, status_state="busy\nagain\x07", pid=4220),
            "t24": self.term("t24", wtab, fg_name=None), "t25": self.term("t25", wtab, pid=4250, fg_pid=4251),
            "t26": self.term("t26", wtab, pid=4260, fg_name="vim"), "t27": self.term("t27", wtab, pid=4270),
            "t23": self.term("t23", wtab, pid=4242, fg_name="zsh"),
        })
        payload = {"version": 1, "space": space, "roles": {"worker": {"model": "claude/opus", "thinking": "high"}}}
        proc = self.run_helper(payload)
        self.assertEqual((proc.returncode, self.assert_real_stdout(proc.stdout)),
                         (0, ([{"version": 1, "action": "launch", "terminal": "t23", "ok": True}], {"version": 1, "ok": True, "done": 1})))
        err_lines = proc.stderr.splitlines()
        self.assertTrue(err_lines and all(line.startswith("skip ") for line in err_lines), proc.stderr)
        self.assertTrue(any("t21" in line for line in err_lines) and any("t22" in line and "busy again" in line for line in err_lines))
        self.assertNotIn("t23", proc.stderr)
        sends = self.sends()
        self.assertTrue(len(sends) == 1 and sends[0][1] == "t23" and sends[0][2].strip() and "--force" not in sends[0][0])

        with self.subTest(case="reread skips when foreground or space changes"):
            self.write_state({"t28": self.term("t28", wtab, pid=4280), "t29": self.term("t29", wtab, pid=4290)},
                             mutations={"t28": [{"foreground": {"pid": 4281, "name": "python3", "cwd": self.work_cwd}}],
                                        "t29": [{"labels": {"herdr.space": "sp-other", "herdr.tab": wtab, "where": "o / 1"}}]})
            proc = self.run_helper(payload)
            self.assertEqual((proc.returncode, self.assert_real_stdout(proc.stdout)), (0, ([], {"version": 1, "ok": True, "done": 0})))
            self.assertTrue("t28" in proc.stderr and "t29" in proc.stderr and self.sends() == [])

        with self.subTest(case="injected IO failure after one finished action keeps partial done"):
            self.write_state({"t23a": self.term("t23a", wtab, pid=4242, fg_name="zsh"), "t23b": self.term("t23b", wtab, pid=4243, fg_name="zsh")})
            orig, calls = role_set.build_shell_launch, [0]
            def flaky(*a, **kw):
                calls[0] += 1
                if calls[0] == 2: raise OSError("injected disk error")
                return orig(*a, **kw)
            code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "build_shell_launch", side_effect=flaky))
            self.assertNotIn("Traceback", err)
            self.assertEqual((len(self.assert_action_fail(code, out, done=1)[0]), len(self.sends())), (1, 1))

        with self.subTest(case="broken roles.json fails without traceback"):
            self.write_state({"t23": self.term("t23", wtab, pid=4242, fg_name="zsh")})
            bad_dir = os.path.join(self.root, "bad-skill")
            os.makedirs(bad_dir, exist_ok=True)
            for raw in (b"\xff\xfe", b"{}"):
                with open(os.path.join(bad_dir, "roles.json"), "wb") as f:
                    f.write(raw)
                code, out, err = self.run_inprocess(payload, mock.patch.object(role_set.spawn._common, "SKILL_DIR", bad_dir))
                self.assertNotIn("Traceback", err)
                actions, last = self.assert_action_fail(code, out, done=0)
                self.assertNotIn("internal error", last["error"])
                self.assertEqual((actions, self.sends()), ([], []))

    @full_edition
    def test_agy_launch_sends_the_first_message_of_spawn_to_the_new_pane(self):
        space, wtab = "sp-demo", role_tab("sp-demo", "worker")
        agy_fg = {"foreground": {"pid": 4301, "cwd": self.work_cwd, "name": "agy", "argv": ["agy", "--model", "x"]}}
        ready = dict(agy_fg, status={"app": "antigravity", "state": "idle"})
        payload = {
            "version": 1, "space": space,
            "roles": {"coordinator": {"model": "agy/neon", "thinking": "xhigh"},
                      "worker": {"model": "agy/neon", "thinking": "xhigh"}},
        }
        existing_coord = self.term("t31", "tb-coord", app="claude-code", status_state="working",
                                   role="coordinator", pid=4310, fg_name="claude")
        self.write_state({
            "t31": existing_coord,
            "t32": self.term("t32", "tb-coord", pid=4320),
            "t30": self.term("t30", wtab, pid=4300),
            "t33": self.term("t33", "tb-user", pid=4330),
        }, mutations={"t32": [None, ready], "t30": [None, ready]})
        proc = self.run_helper(payload)
        actions, last = self.assert_real_stdout(proc.stdout)
        self.assertEqual((proc.returncode, last), (0, {"version": 1, "ok": True, "done": 2}), proc.stderr)
        by_term = {a["terminal"]: a for a in actions}
        self.assertEqual(set(by_term), {"t32", "t30"})
        sends = self.sends()
        for addr, role, is_task in (("t32", "coordinator", False), ("t30", "worker", True)):
            prompt_file = by_term[addr]["role_prompt"]
            self.assertEqual(by_term[addr]["first_message"], "sent")
            self.assertTrue(os.path.isfile(prompt_file))
            matches = [(a, text) for _, a, text in sends if prompt_file in text]
            self.assertEqual([a for a, _ in matches], [addr])
            body = matches[0][1].replace(prompt_file, "").lower()
            self.assertIn(role, body)
            for other in role_set.ROLES:
                if other != role:
                    self.assertNotIn(other, body)
            self.assertTrue(any("reply" in s and role in s for s in body.split(".")), body)
            for task_term in ("task session", "result format"):
                (self.assertIn if is_task else self.assertNotIn)(task_term, body)

        with self.subTest(case="a failed first message keeps the pane address"):
            worker_payload = {"version": 1, "space": space, "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}}
            working = dict(agy_fg, status={"app": "antigravity", "state": "working"})
            self.write_state({"t30": self.term("t30", wtab, pid=4300)}, mutations={"t30": [None, ready, working]})
            proc = self.run_helper(worker_payload)
            actions, last = self.assert_real_stdout(proc.stdout)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((actions[0]["terminal"], actions[0]["first_message"]), ("t30", "not sent"))
            self.assertTrue(actions[0]["first_message_error"])

    @full_edition
    def test_agy_launch_sends_no_first_message_to_a_terminal_that_runs_another_app(self):
        space, wtab = "sp-demo", role_tab("sp-demo", "worker")
        other = {"status": {"app": "claude-code", "state": "idle"},
                 "foreground": {"pid": 4301, "cwd": self.work_cwd, "name": "claude"}}
        payload = {"version": 1, "space": space, "roles": {"worker": {"model": "agy/neon", "thinking": "xhigh"}}}
        self.write_state({"t30": self.term("t30", wtab, pid=4300)}, mutations={"t30": [None, other]})
        code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "AGY_READY_SECONDS", 2))
        actions, last = self.assert_real_stdout(out)
        self.assertEqual((code, last["ok"]), (0, True), err)
        self.assertEqual((actions[0]["terminal"], actions[0]["first_message"]), ("t30", "not sent"))
        self.assertIn("claude", actions[0]["first_message_error"])
        self.assertEqual([addr for _, addr, text in self.sends() if actions[0]["role_prompt"] in text], [])

    @full_edition
    def test_no_handoff_at_or_below_200000_tokens_or_with_unknown_tokens(self):
        space = "sp-demo"
        payload = {"version": 1, "space": space, "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"}}}
        c_msg = lambda u, **kw: {"type": "assistant", **kw, "message": {"role": "assistant", "usage": u}}
        p_msg = lambda u: {"type": "message", "message": {"role": "assistant", "stopReason": "stop", "usage": u}}
        for idx, (label, agent, entries, want) in enumerate((
            ("claude boundary", "claude", [c_msg({"input_tokens": 50000, "cache_read_input_tokens": 140000, "cache_creation_input_tokens": 10000})], 200000),
            ("claude above", "claude", [c_msg({"input_tokens": 100001, "cache_read_input_tokens": 100000})], 200001),
            ("claude zero after high", "claude", [c_msg({"input_tokens": 250000}), c_msg({"input_tokens": 0, "cache_read_input_tokens": 0})], 0),
            ("claude sidechain ignored", "claude", [c_msg({"input_tokens": 180000}), {"type": "system", "subtype": "compact_boundary", "isSidechain": True}, c_msg({"input_tokens": 260000}, isSidechain=True)], 180000),
            ("claude main compaction", "claude", [c_msg({"input_tokens": 250000}), {"type": "system", "subtype": "compact_boundary"}], None),
            ("claude api-request-blob ignored", "claude", [
                c_msg({"input_tokens": 120000, "cache_read_input_tokens": 90000}),
                {"type": "api-request-blob", "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}]}},
            ], 210000),
            ("pi boundary", "pi", [p_msg({"input": 10000, "cacheRead": 190000, "cacheWrite": 0, "output": 300})], 200000),
            ("pi totalTokens only", "pi", [p_msg({"totalTokens": 250000, "output": 400})], None),
        )):
            with self.subTest(case=label):
                tpath = os.path.join(self.root, f"tok-{idx}.jsonl")
                with open(tpath, "w", encoding="utf-8") as f: f.writelines(json.dumps(e) + "\n" for e in entries)
                self.assertEqual(role_set.transcript_tokens(tpath, agent), want)
        self.assertIsNone(role_set.transcript_tokens(os.path.join(self.root, "missing.jsonl"), "claude"))

        coord = lambda a, app, st, pid, **kw: self.term(a, "tb-coord", app=app, status_state=st, role="coordinator", pid=pid, fg_name="claude" if app == "claude-code" else "pi", **kw)
        self.write_claude_transcript(5101, "sess-5101", 50000, 140000, 10000)
        for label, term, want_tok in (("real no-send at boundary", coord("t30", "claude-code", "idle", 5101), 200000),
                                      ("real no-send unknown count", coord("t32", "pi", "idle", 5202, name="demo-coordinator-3"), None)):
            with self.subTest(case=label):
                self.write_state({term["address"]: term})
                dry_proc = self.run_helper(payload, dry_run=True)
                self.assert_no_mutation()
                dry = json.loads(dry_proc.stdout.strip())
                real = self.run_helper(payload)
                self.assertEqual((dry_proc.returncode, dry["coordinator_tokens"], dry["handoff"], real.returncode, self.assert_real_stdout(real.stdout), self.delivered()),
                                 (0, want_tok, False, 0, ([], {"version": 1, "ok": True, "done": 0}), []))

        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        for label, st, muts in (
            ("blocked refuses", "blocked", None), ("missing refuses", None, None), ("unrecognized refuses", "error", None),
            ("idle to working refuses", "idle", {"t33": [{"status": {"app": "claude-code", "state": "working"}}]}),
        ):
            with self.subTest(case=label):
                self.write_state({"t33": coord("t33", "claude-code", st, 5104)}, mutations=muts)
                real = self.run_helper(payload)
                self.assert_action_fail(real.returncode, real.stdout, done=0)
                self.assertEqual(self.delivered(), [])

        with self.subTest(case="done flips to working during transcript scan without send"):
            self.write_state({"t33": coord("t33", "claude-code", "done", 5104)})
            orig, scans = role_set.transcript_tokens, [0]
            def flip(*a, **kw):
                scans[0] += 1
                if scans[0] == 2: self.write_state({"t33": coord("t33", "claude-code", "working", 5104)})
                return orig(*a, **kw)
            code, out, _ = self.run_inprocess(payload, mock.patch.object(role_set, "transcript_tokens", side_effect=flip))
            self.assert_action_fail(code, out, done=0)
            self.assertEqual(self.delivered(), [])

        with self.subTest(case="changed session skips on stderr"):
            self.write_state({"t33": coord("t33", "claude-code", "idle", 5104)},
                             mutations={"t33": [{"pid": 5999, "foreground": {"pid": 5999, "name": "claude", "cwd": self.work_cwd}}]})
            real = self.run_helper(payload)
            self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout), self.delivered()), (0, ([], {"version": 1, "ok": True, "done": 0}), []))
            self.assertIn("t33", real.stderr.lower())

        turn = coord("t33", "claude-code", "working", 5104)
        turn["records"] = {"b1": {"app": "claude-code", "state": "working", "title": "wait"}}
        for label, msg, records, want_staged in (
                ("at the prompt with a background shell stages handoff", "1 shell still running", turn["records"], True),
                ("at the prompt with a string child record stages handoff", "1 shell still running", {"b1": "working"}, True),
                ("real turn refuses", "Run the tests", turn["records"], False)):
            with self.subTest(case=label):
                self.write_state({"t33": dict(turn, records=records, status=dict(turn["status"], msg=msg))})
                real = self.run_helper(payload)
                self.assertEqual(real.returncode, 0 if want_staged else 1, real.stdout + real.stderr)
                if want_staged:
                    self.assert_staged("t33", ["/tenantext:handoff_coordinator", "claude", "claude-opus-5-6", "max"])
                else:
                    self.assert_action_fail(real.returncode, real.stdout, done=0)
                    self.assertEqual(self.delivered(), [])

        for st in ("done", "idle"):
            with self.subTest(case=f"above 200000 {st} stages handoff with no Enter"):
                self.write_state({"t33": coord("t33", "claude-code", st, 5104)})
                real = self.run_helper(payload)
                self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout)),
                                 (0, ([{"version": 1, "action": "handoff_staged", "terminal": "t33", "ok": True}],
                                      {"version": 1, "ok": True, "done": 1})), real.stdout + real.stderr)
                self.assert_staged("t33", ["/tenantext:handoff_coordinator", "claude", "claude-opus-5-6", "max"])

    @full_edition
    def test_handoff_command_carries_the_task_role_choices_last(self):
        roles = {"coordinator": {"model": "claude/fable", "thinking": "medium"},
                 "reviewer": {"model": "codex/astra", "thinking": "low"},
                 "worker": {"model": "claude/opus", "thinking": "medium"},
                 "researcher": {"model": "claude/sonnet", "thinking": "high"}}
        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        self.write_state({"t33": self.term("t33", "tb-coord", app="claude-code", status_state="done", role="coordinator", pid=5104, fg_name="claude")})
        real = self.run_helper({"version": 1, "space": "sp-demo", "roles": roles})
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        # A run with a handoff sends no role models notice (assert_staged: no `hc send`).
        self.assert_staged("t33", [
            "/tenantext:handoff_coordinator", "claude", "claude-fable-5-2", "medium",
            f"roles=researcher:claude:claude-sonnet-5-6:high,worker:claude:claude-opus-5-6:medium,reviewer:pi:{role_set.CODEX_MODELS['codex/astra']}:low"])

    @full_edition
    def test_handoff_command_is_in_the_answer_with_unknown_tokens_and_null_without_choice_or_coordinator(self):
        coord = {"coordinator": {"model": "claude/fable", "thinking": "medium"}}
        worker = {"worker": {"model": "claude/opus", "thinking": "medium"}}
        claude = self.term("t33", "tb-coord", app="claude-code", status_state="idle", role="coordinator", fg_name="claude")
        pi = self.term("t34", "tb-coord", app="pi", status_state="idle", role="coordinator", fg_name="pi")
        pi_agent = dict(self.term("t36", "tb-coord", role="coordinator", fg_name="pi"), agent="pi")
        shell = self.term("t35", "tb-coord")
        args = "claude claude-fable-5-2 medium"
        for label, term, roles, want in (
                ("claude", claude, {**coord, **worker},
                 f"/tenantext:handoff_coordinator {args} roles=worker:claude:claude-opus-5-6:medium"),
                ("pi", pi, coord, f"/handoff_coordinator {args}"),
                ("google/helium", pi, {"coordinator": {"model": "google/helium", "thinking": "minimal"}},
                 "/handoff_coordinator pi google-ai-ultra/gemini-helium minimal"),
                ("pi in the top-level agent only", pi_agent, coord, f"/handoff_coordinator {args}"),
                ("no coordinator choice", claude, worker, None),
                ("no live coordinator", shell, coord, None)):
            with self.subTest(case=label):
                self.write_state({term["address"]: term})
                dry = self.run_helper({"version": 1, "space": "sp-demo", "roles": roles}, dry_run=True)
                out = json.loads(dry.stdout)
                self.assertEqual((dry.returncode, out["handoff_command"]), (0, want))
                if label == "claude":
                    self.assertEqual((out["coordinator_tokens"], out["handoff"]), (None, False))
                real = self.run_helper({"version": 1, "space": "sp-demo", "roles": roles})
                last = json.loads(real.stdout.splitlines()[-1])
                self.assertEqual((real.returncode, last["handoff_command"]), (0, want), real.stdout)

    @full_edition
    def test_an_agy_coordinator_choice_and_a_live_agy_coordinator_both_stage_handoff(self):
        payload = {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "agy/neon", "thinking": "xhigh"}}}
        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        self.write_state({"t33": self.term("t33", "tb-coord", app="claude-code", status_state="done", role="coordinator", pid=5104, fg_name="claude")})
        real = self.run_helper(payload)
        self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
        # The slug carries the effort, so the command gives no second thinking level (spawn.py refuses another
        # effort and accepts the same one).
        self.assert_staged("t33", ["/tenantext:handoff_coordinator", "agy", "gemini-4-neon-xhigh"])

        # A live agy coordinator above 200000 tokens stages /handoff_coordinator with the choices of the set.
        proc_root = os.path.join(self.root, "proc-agy-handoff")
        agy_home = os.path.join(self.root, "agy-home-handoff")
        self.write_agy_transcript(agy_home, "conv-handoff", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "input_tokens": 150000, "cache_read_tokens": 100000},
        ])
        self.write_proc_entry(proc_root, agy_home, 5105, "bash", children=[5106])
        self.write_proc_entry(proc_root, agy_home, 5106, "agy", ppid=5105, lock_ids=("conv-handoff",))
        self.write_state({"t34": self.term("t34", "tb-coord", app="antigravity", status_state="idle", role="coordinator",
                                           pid=5105, fg_pid=5106, fg_name="agy")})
        agy_payload = {"version": 1, "space": "sp-demo", "roles": {
            "coordinator": {"model": "agy/neon", "thinking": "xhigh"},
            "worker": {"model": "claude/opus", "thinking": "medium"},
            "reviewer": {"model": "codex/astra", "thinking": "low"},
        }}
        code, out, err = self.run_inprocess(
            agy_payload,
            mock.patch.object(role_set, "PROC_ROOT", proc_root),
            mock.patch.object(role_set, "AGY_HOME", agy_home),
        )
        self.assertEqual((code, self.assert_real_stdout(out)),
                         (0, ([{"version": 1, "action": "handoff_staged", "terminal": "t34", "ok": True}],
                              {"version": 1, "ok": True, "done": 1})), out + err)
        want_words = ["/handoff_coordinator", "agy", "gemini-4-neon-xhigh",
                      f"roles=worker:claude:claude-opus-5-6:medium,reviewer:pi:{role_set.CODEX_MODELS['codex/astra']}:low"]
        self.assert_staged("t34", want_words)
        self.assertEqual("".join(part for _, part in self.typed()), " ".join(want_words) + " ")
        self.assertTrue(any("--if-app=antigravity" in call for call in self.type_calls()), self.type_calls())

    NOTICE_ROLES = {"coordinator": {"model": "claude/fable", "thinking": "medium"},
                    "reviewer": {"model": "codex/astra", "thinking": "low"},
                    "worker": {"model": "claude/opus", "thinking": "medium"},
                    "researcher": {"model": "claude/sonnet", "thinking": "high"}}

    def notice_coordinator(self, state, msg=None):
        coord = self.term("t33", "tb-coord", app="claude-code", status_state=state, role="coordinator", pid=5101, fg_name="claude")
        if msg is not None:
            coord["status"]["msg"] = msg
        self.write_state({"t33": coord})

    @full_edition
    def test_dry_run_role_models_text_gives_copy_text_for_task_roles_and_null_without_one(self):
        expected_inputs = (
            "researcher (also scout): --harness claude --model claude-sonnet-5-6 --thinking high",
            "worker: --harness claude --model claude-opus-5-6 --thinking medium",
            f"reviewer: --harness pi --model {role_set.CODEX_MODELS['codex/astra']} --thinking low",
        )
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}

        # Empty space (no live coordinator)
        self.write_state({})
        empty_dry = self.run_helper(payload, dry_run=True)
        empty_out = json.loads(empty_dry.stdout)
        self.assertEqual(empty_dry.returncode, 0)
        self.assertTrue(empty_out["role_models_text"].startswith("[Herdr app Role models]"))
        for part in expected_inputs:
            self.assertIn(part, empty_out["role_models_text"])

        # Planned handoff (coordinator above 200000 tokens)
        self.write_claude_transcript(5101, "sess-5101", 100001, 100000, 0)
        self.notice_coordinator("idle")
        handoff_dry = self.run_helper(payload, dry_run=True)
        handoff_out = json.loads(handoff_dry.stdout)
        self.assertEqual((handoff_dry.returncode, handoff_out["handoff"]), (0, True))
        self.assertEqual(handoff_out["role_models_text"], empty_out["role_models_text"])

        # Notice already sent (role_models becomes False, role_models_text stays present)
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        real = self.run_helper(payload)
        actions, _ = self.assert_real_stdout(real.stdout)
        self.wait_result(actions[0]["result"])
        sent_dry = self.run_helper(payload, dry_run=True)
        sent_out = json.loads(sent_dry.stdout)
        self.assertEqual(sent_dry.returncode, 0)
        self.assertEqual(sent_out["role_models_text"], empty_out["role_models_text"])

        # No task role -> null
        roles = {"coordinator": {"model": "claude/fable", "thinking": "medium"}}
        no_task = self.run_helper({"version": 1, "space": "sp-demo", "roles": roles}, dry_run=True)
        self.assertEqual((no_task.returncode, json.loads(no_task.stdout)["role_models_text"]), (0, None))

    @full_edition
    def test_start_with_no_handoff_tells_the_coordinator_the_role_models_once(self):
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        self.notice_coordinator("idle")
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}
        real = self.run_helper(payload)
        actions, last = self.assert_real_stdout(real.stdout)
        self.assertEqual((real.returncode, [a["action"] for a in actions], last["ok"]), (0, ["role_models"], True), real.stdout + real.stderr)
        self.wait_result(actions[0]["result"])
        sends = self.sends()
        self.assertEqual([(s[1], s[0].get("--if")) for s in sends], [("t33", ["idle"])])
        self.assertEqual(sends[0][2].split(" The ", 1)[0], role_set.START_NOTICE_PREFIX)
        self.assertEqual(role_set.spawn.notice_roles(sends[0][2]), {
            "coordinator": {"harness": "claude", "model": "claude-fable-5-2", "thinking": "medium"},
            "researcher": {"harness": "claude", "model": "claude-sonnet-5-6", "thinking": "high"},
            "worker": {"harness": "claude", "model": "claude-opus-5-6", "thinking": "medium"},
            "reviewer": {"harness": "pi", "model": role_set.CODEX_MODELS["codex/astra"], "thinking": "low"}})
        again = self.run_helper(payload)
        skipped = {"version": 1, "action": "role_models", "terminal": "t33", "ok": True, "skipped": "already_sent"}
        self.assertEqual((again.returncode, self.assert_real_stdout(again.stdout)[0], self.sends()),
                         (0, [dict(skipped, outcome="ok")], []), again.stdout + again.stderr)

    @full_edition
    def test_a_notice_with_an_uncertain_delivery_is_unknown_and_never_goes_out_twice(self):
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        self.notice_coordinator("idle")
        with open(self.state_path, encoding="utf-8") as f: idle = json.load(f)
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}
        record = os.path.join(self.state_dir, "role-set", "notice-last.json")
        panel = "Do you want to go on?\n\nenter to confirm · esc to cancel"
        for case, direct, change, outcome in (
                ("a timeout in the background", False, {"send_errors": {"t33": ["timeout", 1]}}, "unknown"),
                ("a timeout of the direct send", True, {"send_errors": {"t33": ["timeout", 1]}}, "unknown"),
                ("a lost connection", False, {"send_errors": {"t33": ["unavailable", 5]}}, "unknown"),
                ("a reply with started null", False, {"null_started": ["t33"]}, "unknown"),
                ("a reply with started null and a panel afterwards", False, {"null_started": ["t33"], "panel_after": panel},
                 "unknown"),
                ("a kind with another exit code", False, {"send_errors": {"t33": ["blocked", 5]}}, "unknown"),
                ("a refusal that typed nothing", False, {"send_errors": {"t33": ["draft_held", 12]}}, "error")):
            with self.subTest(case=case):
                with contextlib.suppress(FileNotFoundError): os.unlink(record)
                with open(self.state_path, "w", encoding="utf-8") as f: json.dump(dict(idle, run_fails=direct, **change), f)
                first = self.run_helper(payload)
                actions, _ = self.assert_real_stdout(first.stdout)
                if direct:
                    self.assertEqual(actions, [])
                    self.assertIn("role models notice unknown: ", first.stderr)
                else:
                    self.assertEqual(self.wait_result(actions[0]["result"])["outcome"], outcome)
                self.assertEqual(len(self.sends()), 1)
                with open(record, encoding="utf-8") as f: entry = json.load(f).get("t33")
                if outcome == "error":  # certainly nothing was typed: the next Start sends again
                    self.assertIsNone(entry)
                    again = self.run_helper(payload)
                    self.assertEqual(self.wait_result(self.assert_real_stdout(again.stdout)[0][0]["result"])["outcome"], outcome)
                    self.assertEqual(len(self.sends()), 1)
                    continue
                self.assertEqual(entry["outcome"], outcome)
                again = self.run_helper(payload)
                self.assertEqual([(a.get("skipped"), a.get("outcome")) for a in self.assert_real_stdout(again.stdout)[0]],
                                 [("already_sent", outcome)], again.stdout + again.stderr)
                self.assertEqual(self.sends(), [])

    @full_edition
    def test_two_starts_at_once_send_one_notice(self):
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        self.notice_coordinator("idle")
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}
        plan_notice, other = role_set.plan_notice, []

        def plan_then_other_start(plan, roles):
            notice = plan_notice(plan, roles)
            run = self.run_helper(payload)  # the other Start reserves and sends between the plan and the reservation
            self.wait_result(self.assert_real_stdout(run.stdout)[0][0]["result"])
            other.extend(self.sends())
            return notice
        code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "plan_notice", plan_then_other_start))
        self.assertEqual((code, [(a.get("skipped"), a.get("outcome")) for a in self.assert_real_stdout(out)[0]]),
                         (0, [("already_sent", "ok")]), out + err)
        self.assertEqual((len(other), self.sends()), (1, other))

    @full_edition
    def test_a_child_that_cannot_delete_its_job_sends_nothing(self):
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        self.notice_coordinator("idle")
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}
        real_hc, unlink = role_set.hc, os.unlink

        def denied(path, *args, **kwargs):
            if "notice-job-" in str(path): raise PermissionError(path)
            return unlink(path, *args, **kwargs)
        for case, lost in (("the parent got the reply", False), ("the reply got lost and the parent can delete the job", True)):
            with self.subTest(case=case):
                def hc(*args, **kwargs):
                    if args[0] != "run": return real_hc(*args, **kwargs)
                    with mock.patch.object(role_set.os, "unlink", denied), self.assertRaises(SystemExit):
                        role_set.send_handoff_child(args[-1])
                    return (124, None, "timeout") if lost else (0, {"address": "t99"}, "")
                code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "hc", hc))
                actions = self.assert_real_stdout(out)[0]
                self.assertEqual((code, self.wait_result(actions[0]["result"])["outcome"], self.sends()),
                                 (0, "not_delivered", []), out + err)
                self.assertTrue(json.loads(self.run_helper(payload, dry_run=True).stdout)["role_models"])

    @full_edition
    def test_a_role_models_notice_goes_out_one_time_after_a_slow_start_and_never_into_an_open_panel(self):
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        self.notice_coordinator("idle")
        with open(self.state_path, encoding="utf-8") as f: state = json.load(f)
        rule = "\u2500" * 40
        panel = f"history\n{rule}\n  1. Yes\n\n  enter to confirm \u00b7 esc to cancel\n{rule}\n\u276f \n{rule}\n  footer"
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}

        def start(**change):  # run_helper starts a new log
            with open(self.state_path, "w", encoding="utf-8") as f: json.dump(dict(state, no_turn=["t33"], **change), f)
            run = self.run_helper(payload)
            actions, last = self.assert_real_stdout(run.stdout)
            self.assertEqual(run.returncode == 0, last["ok"])
            return last["ok"], [a.get("skipped") or self.wait_result(a["result"])["outcome"] for a in actions], len(self.sends())

        for _start in ("first", "next"):
            self.assertEqual(start(screens={"t33": {"text": panel}}), (False, [], 0))
            self.assertFalse(os.path.exists(os.path.join(self.state_dir, "role-set", "notice-last.json")))
        self.assertEqual(start(), (True, ["unknown"], 1))
        self.assertEqual(start(), (True, ["already_sent"], 0))

    @full_edition
    def test_role_models_notice_waits_for_the_end_of_a_turn(self):
        self.write_claude_transcript(5101, "sess-5101", 50000, 0, 0)
        self.notice_coordinator("working", msg="Run the tests")
        payload = {"version": 1, "space": "sp-demo", "roles": self.NOTICE_ROLES}
        real = self.run_helper(payload)
        self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout)[0], self.sends()), (0, [], []), real.stdout + real.stderr)
        self.assertIn("t33", real.stderr)
        self.notice_coordinator("idle")
        later = self.run_helper(payload)
        actions, _ = self.assert_real_stdout(later.stdout)
        self.wait_result(actions[0]["result"])
        self.assertEqual([s[1] for s in self.sends()], ["t33"])

    def write_pi_session(self, sid, started, tokens, *, folder=None, cwd=None, extra=()):
        """A Pi session file with one assistant turn of `tokens` (input + 1000 cacheRead) and its path."""
        folder = folder or os.path.join(self.home, ".pi", "agent", "sessions", role_set._common.pi_session_dir_name(self.work_cwd))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{sid}.jsonl")
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))
        rows = [{"type": "session", "version": 3, "id": sid, "cwd": self.work_cwd if cwd is None else cwd, "timestamp": stamp},
                {"type": "message", "message": {"role": "assistant", "stopReason": "stop",
                                                "usage": {"input": tokens - 1000, "cacheRead": 1000, "cacheWrite": 0}}},
                *extra]
        with open(path, "w", encoding="utf-8") as f: f.writelines(json.dumps(r) + "\n" for r in rows)
        return path

    def pi_meter(self, payload):
        """(--coordinator-tokens count, dry-run coordinator_tokens, dry-run handoff) of sp-demo, with no mutation.

        Both run in the folder of the pane, where a header cwd relative to the helper would match it."""
        with contextlib.chdir(self.work_cwd):
            meter = self.run_raw(["--coordinator-tokens"])
            self.assert_no_mutation()
            dry = self.run_helper(payload, dry_run=True)
        self.assert_no_mutation()
        self.assertEqual((meter.returncode, dry.returncode), (0, 0), meter.stdout + meter.stderr + dry.stdout + dry.stderr)
        out = json.loads(dry.stdout)
        return json.loads(meter.stdout)["spaces"]["sp-demo"], out["coordinator_tokens"], out["handoff"]

    def test_pi_meter_counts_the_live_session_record_and_never_decides_a_handoff(self):
        payload = {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "codex/sol", "thinking": "high"}}}
        staged_words = ["/handoff_coordinator", "pi", role_set.CODEX_MODELS["codex/sol"], "high"]
        now = time.time()
        coord = self.term("t40", "tb-coord", app="pi", status_state="idle", role="coordinator", pid=7401, fg_name="pi", name="demo-coordinator-1")
        record = {"name": "demo-coordinator-1", "pane_id": "t40", "harness": "pi", "role": "coordinator",
                  "workspace_id": "sp-demo", "backend": "herdr-core", "created_at_epoch": now - 50}
        self.put_record("t40", record)
        # A resumed session that started before the terminal, and a later session of another pane in the same folder.
        resumed = self.write_pi_session("00000000-0000-4000-8000-00000000000a", now - 3600, 81000)
        sibling = self.write_pi_session("00000000-0000-4000-8000-00000000000b", now - 10, 341000)
        saved = dict(record, pi_session={"pane_id": "t40", "path": os.path.realpath(sibling),
                                         "cwd": os.path.realpath(self.work_cwd), "saved_at_epoch": now})

        def live(path, sid=None, app="pi", **terminal):
            sid = sid or os.path.basename(path)[:-len(".jsonl")]
            self.write_state({"t40": dict(coord, records={"desktop-chat": {"app": app, "title": sid, "msg": path, "state": "idle"}}, **terminal)})

        with self.subTest(case="resumed session in a folder with a later sibling"):
            live(resumed)
            self.assertEqual(self.pi_meter(payload), (81000, 81000, False))
        with self.subTest(case="above 200000 by the live record only: the meter shows it, no handoff"):
            live(sibling)
            self.assertEqual(self.pi_meter(payload), (341000, 341000, False))
            real = self.run_helper(payload)
            self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout), self.delivered()),
                             (0, ([], {"version": 1, "ok": True, "done": 0}), []), real.stdout + real.stderr)

        self.put_record("t40", saved)
        with self.subTest(case="a saved link above 200000 still hands off when the live record shows less"):
            live(resumed)
            self.assertEqual(self.pi_meter(payload), (81000, 81000, True))
        with self.subTest(case="live Pi by name and by command"):
            live(resumed, foreground=dict(coord["foreground"], argv=["/usr/bin/node", "/opt/pi/bin/pi.js", "--resume"]))
            self.assertEqual(self.pi_meter(payload), (81000, 81000, True))
        # No live Pi signal, or a foreground command of another agent: the saved count, as before the live record.
        for label, terminal in (("saved role record only", {"status": {}, "foreground": dict(coord["foreground"], name="bash")}),
                                ("foreground command of another agent", {"foreground": dict(coord["foreground"], argv=["claude"])})):
            with self.subTest(case=f"no live Pi identity: {label}"):
                live(resumed, **terminal)
                self.assertEqual(self.pi_meter(payload), (341000, 341000, True))
        # A real Start never reads the live record: one that fails, or that would outlast the run, stages the same handoff.
        for label, patches in (("normal", ()), ("live record read fails at the run deadline", (
                mock.patch.object(role_set, "_live_pi_tokens", side_effect=role_set._DeadlineExceeded),))):
            with self.subTest(case=f"real Start with a saved link above 200000: {label}"):
                live(resumed)
                self.put_record("t40", saved)
                code, out, err = self.run_inprocess(payload, *patches)
                self.assertEqual((code, [a["action"] for a in self.assert_real_stdout(out)[0]]), (0, ["handoff_staged"]), out + err)
                self.assert_staged("t40", staged_words)

        self.put_record("t40", saved)
        # Older than the saved session, so that the saved link stays valid (a newer session in its folder ends it).
        outside = self.write_pi_session("00000000-0000-4000-8000-00000000000c", now - 7200, 50000, folder=os.path.join(self.root, "elsewhere"))
        other_cwd = self.write_pi_session("00000000-0000-4000-8000-00000000000d", now - 7200, 50000, cwd=self.root)
        link = os.path.join(os.path.dirname(resumed), "00000000-0000-4000-8000-00000000000e.jsonl")
        os.symlink(resumed, link)
        compacted = self.write_pi_session("00000000-0000-4000-8000-00000000000f", now - 7200, 250000, extra=[{"type": "compaction"}])
        empty_cwd = self.write_pi_session("00000000-0000-4000-8000-000000000010", now - 7200, 50000, cwd="")
        relative_cwd = self.write_pi_session("00000000-0000-4000-8000-000000000011", now - 7200, 50000, cwd=".")
        # A present record that fails a check gives null, never the saved count; the saved link still decides the handoff.
        for label, args in (("compaction", (compacted,)), ("other session id", (resumed, "00000000-0000-4000-8000-00000000000b")),
                            ("outside the Pi sessions folders", (outside,)), ("other cwd", (other_cwd,)),
                            ("link", (link, "00000000-0000-4000-8000-00000000000a")), ("other app", (resumed, None, "claude")),
                            ("relative path", ("x.jsonl", "x")), ("empty header cwd", (empty_cwd,)),
                            ("relative header cwd", (relative_cwd,))):
            with self.subTest(case=f"refused live record: {label}"):
                live(*args)
                self.assertEqual(self.pi_meter(payload), (None, None, True))
        with self.subTest(case="refused live record: null"):
            self.write_state({"t40": dict(coord, records={"desktop-chat": None})})
            self.assertEqual(self.pi_meter(payload), (None, None, True))

    def test_pi_meter_rejects_an_unsafe_total_only_in_its_own_space(self):
        # Each usage field is safe on its own. Only the first sum exceeds the app's safe integer range.
        terminals = {}
        for addr, space, tokens in (("t40", "sp-bad", 2**53), ("t41", "sp-good", 2**53 - 1)):
            coord = self.term(addr, "tb-coord", space=space, app="pi", status_state="idle", role="coordinator", fg_name="pi")
            path = self.write_pi_session(space, time.time() - 100, tokens)
            coord["records"] = {"desktop-chat": {"app": "pi", "title": space, "msg": path}}
            terminals[addr] = coord
        self.write_state(terminals)
        meter = self.run_raw(["--coordinator-tokens"])
        self.assertEqual(meter.returncode, 0, meter.stdout + meter.stderr)
        self.assertEqual(json.loads(meter.stdout)["spaces"], {"sp-bad": None, "sp-good": 2**53 - 1})
        self.assert_no_mutation()

    def test_pi_meter_counts_an_astra_xhigh_session_by_its_input_side(self):
        # The saved role choice (astra high) differs from the running effort (xhigh); the meter reads only the session.
        payload = {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "codex/astra", "thinking": "high"}}}
        now = time.time()
        coord = self.term("t40", "tb-coord", app="pi", status_state="idle", role="coordinator", pid=7401, fg_name="pi", name="demo-coordinator-1")
        self.put_record("t40", {"name": "demo-coordinator-1", "pane_id": "t40", "harness": "pi", "role": "coordinator",
                                "workspace_id": "sp-demo", "backend": "herdr-core", "created_at_epoch": now - 50})
        sid = "00000000-0000-4000-8000-0000000000a5"

        def turn(fresh, cached, output, stop="stop"):
            # Pi's Responses usage: input excludes the cached tokens, reasoning is part of output, totalTokens adds output.
            usage = {"input": fresh, "cacheRead": cached, "cacheWrite": 0, "output": output, "totalTokens": fresh + cached + output}
            return {"type": "message", "message": {"role": "assistant", "provider": "openai-codex", "model": "gpt-6.3-astra",
                                                    "stopReason": stop, "usage": usage}}

        # A session that switched to openai-codex/gpt-6.3-astra at xhigh after its first turn.
        path = self.write_pi_session(sid, now - 40, 51000, extra=[
            {"type": "model_change", "provider": "openai-codex", "modelId": "gpt-6.3-astra"},
            {"type": "thinking_level_change", "thinkingLevel": "xhigh"},
            turn(2000, 79000, 15000), turn(9000, 200000, 4000, stop="aborted")])
        self.write_state({"t40": dict(coord, records={"desktop-chat": {"app": "pi", "title": sid, "msg": path, "state": "idle"}})})
        # The input side of the last finished turn (2000 + 79000): not output, not totalTokens, not the aborted turn.
        self.assertEqual(self.pi_meter(payload), (81000, 81000, False))

    @full_edition
    def test_coordinator_tokens_reports_every_space_in_one_call_with_fallback(self):
        self.write_claude_transcript(6101, "sess-exp", 100000, 20000, 0)
        self.write_claude_transcript(6102, "sess-exp-fb", 350000, 0, 0)
        self.write_claude_transcript(6103, "sess-fb1", 10000, 300000, 4662)
        self.write_claude_transcript(6104, "sess-fbc", 0, 0, 0)
        self.write_claude_transcript(6105, "sess-tab2", 99000, 0, 0)
        self.write_claude_transcript(6106, "sess-worker", 88000, 0, 0)
        self.write_claude_transcript(6107, "sess-wtab", 77000, 0, 0)
        self.write_claude_transcript(6108, "sess-named", 66000, 0, 0)

        exp_coord = self.term("t61", "tb-exp-2", space="sp-explicit", app="claude-code", status_state="idle", role="coordinator", pid=6101, fg_name="claude", where="exp / 2")
        exp_coord["created_ms"] -= 60000
        exp_fallback = self.term("t62", "tb-exp-1", space="sp-explicit", app="claude-code", status_state="idle", pid=6102, fg_name="claude", where="exp / 1")
        fb1 = self.term("t63", "tb-fb1", space="sp-fallback-one", app="claude-code", status_state="idle", pid=6103, fg_name="claude", where="tenant-herdr / 1")
        fbc = self.term("t64", "tb-fbc", space="sp-fallback-coord", app="claude-code", status_state="idle", pid=6104, fg_name="claude", where="proj / coordinator")
        nc_shell = self.term("t65", "tb-nc1", space="sp-no-coord", pid=6100, fg_name="bash", where="nc / 1")
        nc_tab2 = self.term("t66", "tb-nc2", space="sp-no-coord", app="claude-code", status_state="idle", pid=6105, fg_name="claude", where="nc / 2")
        nc_worker = self.term("t67", "tb-nc1", space="sp-no-coord", app="claude-code", status_state="idle", role="worker", pid=6106, fg_name="claude", where="nc / 1")
        nc_wtab = self.term("t68", role_tab("sp-no-coord", "worker"), space="sp-no-coord", app="claude-code", status_state="idle", pid=6107, fg_name="claude", where="nc / 1")
        nc_named = self.term("t69", "tb-nc1", space="sp-no-coord", app="claude-code", status_state="idle", pid=6108, fg_name="claude", name="nc-reviewer-1", where="nc / 1")
        pi_unknown = self.term("t70", "tb-pi1", space="sp-pi-unknown", app="pi", status_state="idle", pid=6109, fg_name="pi", where="pi / 1")
        no_space = {"address": "t71", "state": "live", "cwd": self.work_cwd, "pid": 6110, "created_ms": time.time() * 1000,
                    "labels": {}, "foreground": {"pid": 6110, "name": "bash"}, "status": {}}
        remote = self.term("otherhost/t99", "tb-r1", space="sp-remote", app="claude-code", status_state="idle", role="coordinator", pid=6111, fg_name="claude")

        self.write_state({
            "t61": exp_coord, "t62": exp_fallback, "t63": fb1, "t64": fbc,
            "t65": nc_shell, "t66": nc_tab2, "t67": nc_worker, "t68": nc_wtab, "t69": nc_named,
            "t70": pi_unknown, "t71": no_space, "otherhost/t99": remote,
        })
        proc = self.run_raw(["--coordinator-tokens"])
        lines = proc.stdout.strip().splitlines()
        self.assertEqual((proc.returncode, len(lines)), (0, 1), proc.stdout + proc.stderr)
        self.assertEqual(json.loads(lines[0]), {
            "version": 1,
            "ok": True,
            "spaces": {
                "sp-explicit": 120000,
                "sp-fallback-coord": 0,
                "sp-fallback-one": 314662,
                "sp-no-coord": None,
                "sp-pi-unknown": None,
            },
        })
        self.assert_no_mutation()
        self.assertFalse(any(len(c) > 2 and c[1] == "get" and c[2] == "otherhost/t99" for c in self.calls()))

        with self.subTest(case="empty core"):
            self.write_state({})
            proc = self.run_raw(["--coordinator-tokens"])
            self.assertEqual((proc.returncode, json.loads(proc.stdout.strip())), (0, {"version": 1, "ok": True, "spaces": {}}))

    @full_edition
    def test_start_hands_off_a_first_tab_coordinator_with_no_role_record(self):
        space = "sp-unlabeled"
        self.write_claude_transcript(6201, "sess-t1d7", 14662, 300000, 0)
        self.write_claude_transcript(6202, "sess-explicit", 50000, 0, 0)
        payload = {"version": 1, "space": space, "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"}}}

        t1d7 = self.term("t1d7", "tb-first", space=space, app="claude-code", status_state="idle", pid=6201, fg_name="claude", where="tenant-herdr / 1")
        self.write_state({"t1d7": t1d7})
        dry = self.run_helper(payload, dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        out = json.loads(dry.stdout.strip())
        self.assertEqual((out["ok"], out["coordinator_tokens"], out["handoff"], out["role_models"]), (True, 314662, True, False))
        self.assert_no_mutation()

        real = self.run_helper(payload)
        self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout)),
                         (0, ([{"version": 1, "action": "handoff_staged", "terminal": "t1d7", "ok": True}],
                              {"version": 1, "ok": True, "done": 1})), real.stdout + real.stderr)
        # The command is typed with a trailing space for the owner's text, and nothing presses Enter.
        self.assert_staged("t1d7", ["/tenantext:handoff_coordinator", "claude", "claude-opus-5-6", "max"])
        self.assertEqual("".join(part for _, part in self.typed()), "/tenantext:handoff_coordinator claude claude-opus-5-6 max ")

        with self.subTest(case="second tab unlabeled is not a coordinator"):
            tab2 = self.term("t1d8", "tb-second", space=space, app="claude-code", status_state="idle", pid=6201, fg_name="claude", where="tenant-herdr / 2")
            self.write_state({"t1d8": tab2})
            dry2 = self.run_helper(payload, dry_run=True)
            out2 = json.loads(dry2.stdout.strip())
            self.assertEqual((dry2.returncode, out2["coordinator_tokens"], out2["handoff"]), (0, None, False))

        with self.subTest(case="explicit coordinator wins over fallback in dry run"):
            explicit = self.term("t1d9", "tb-second", space=space, app="claude-code", status_state="idle", role="coordinator", pid=6202, fg_name="claude", where="tenant-herdr / 2")
            explicit["created_ms"] -= 60000
            self.write_state({"t1d7": t1d7, "t1d9": explicit})
            dry3 = self.run_helper(payload, dry_run=True)
            out3 = json.loads(dry3.stdout.strip())
            self.assertEqual((dry3.returncode, out3["coordinator_tokens"], out3["handoff"]), (0, 50000, False))

    @full_edition
    def test_start_sends_nothing_to_a_first_tab_target_that_is_not_safe(self):
        space = "sp-unlabeled"
        payload = {"version": 1, "space": space,
                   "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"},
                             "worker": {"model": "claude/opus"}}}
        self.write_claude_transcript(6201, "sess-6201", 14662, 300000, 0)
        self.write_claude_transcript(6301, "sess-6301", 14662, 300000, 0)
        self.write_claude_transcript(6302, "sess-6302", 50000, 200000, 0)
        self.write_claude_transcript(6303, "sess-6303", 50000, 0, 0)
        first = lambda addr, pid, **kw: self.term(addr, "tb-first", space=space, pid=pid, where="tenant-herdr / 1", **kw)
        agent = lambda addr, pid, **kw: first(addr, pid, app="claude-code", fg_name="claude", **kw)

        with self.subTest(case="roleless record with non-agent foreground gets nothing"):
            self.write_state({"t1e1": first("t1e1", 6301, status_state="idle", fg_name="vim")})
            self.put_record("t1e1", {"pane_id": "t1e1", "harness": "claude", "backend": "herdr-core", "created_at_epoch": time.time()})
            dry = json.loads(self.run_helper(payload, dry_run=True).stdout.strip())
            self.assertEqual((dry["coordinator_tokens"], dry["handoff"], dry["role_models"]), (None, False, False))
            real = self.run_helper(payload)
            self.assertEqual((real.returncode, self.delivered()), (0, []), real.stdout + real.stderr)

        with self.subTest(case="shell foreground with stale app metadata gets nothing"):
            self.write_state({"t1e3": first("t1e3", 6301, app="claude-code", status_state="idle", fg_name="bash")})
            dry = json.loads(self.run_helper(payload, dry_run=True).stdout.strip())
            self.assertEqual((dry["coordinator_tokens"], dry["handoff"], dry["role_models"]), (None, False, False))
            real = self.run_helper(payload)
            self.assertEqual((real.returncode, self.delivered()), (0, []), real.stdout + real.stderr)

        with self.subTest(case="unknown app gets nothing"):
            self.write_state({"t1e7": first("t1e7", 6301, app="vim", status_state="idle", fg_name="vim")})
            dry = json.loads(self.run_helper(payload, dry_run=True).stdout.strip())
            self.assertFalse(dry["role_models"])
            real = self.run_helper(payload)
            self.assertEqual((real.returncode, self.delivered()), (0, []), real.stdout + real.stderr)

        with self.subTest(case="an agent in a turn gets nothing"):
            turn = agent("t1d7", 6201, status_state="working")
            turn["status"]["msg"] = "Run the tests"
            self.write_state({"t1d7": turn})
            real = self.run_helper(payload)
            self.assert_action_fail(real.returncode, real.stdout, done=0)
            self.assertEqual(self.delivered(), [])

        with self.subTest(case="two first-tab fallback candidates of any harness suppress handoff and notice"):
            older_claude = agent("t1e2", 6302, status_state="idle")
            older_claude["created_ms"] -= 30000
            newer_agy = first("t1e4", 6304, app="antigravity", status_state="idle", fg_name="agy")
            older_agy = first("t1e5", 6305, app="antigravity", status_state="idle", fg_name="agy")
            older_agy["created_ms"] -= 30000
            for pair_name, terms, want_tokens in (
                ("two claude", {"t1d7": agent("t1d7", 6201, status_state="idle"), "t1e2": older_claude}, 314662),
                ("mixed agy and claude", {"t1e4": newer_agy, "t1e2": older_claude}, None),
                ("two agy", {"t1e4": newer_agy, "t1e5": older_agy}, None),
            ):
                with self.subTest(pair=pair_name):
                    self.write_state(terms)
                    dry = json.loads(self.run_helper(payload, dry_run=True).stdout.strip())
                    self.assertEqual((dry["handoff"], dry["role_models"]), (False, False))
                    if want_tokens is not None:
                        self.assertEqual(dry["coordinator_tokens"], want_tokens)
                    real = self.run_helper(payload)
                    self.assertEqual((real.returncode, self.delivered()), (0, []), real.stdout + real.stderr)

        sole = agent("t1d7", 6201, status_state="idle")
        peer = agent("t1e2", 6302, status_state="idle")
        with self.subTest(case="the stage refuses when a second fallback candidate appears after planning"):
            self.write_state({"t1d7": sole})
            orig_check = role_set.validate_coordinator_transcript
            def add_peer_after_plan(*a, **kw):
                self.write_state({"t1d7": sole, "t1e2": peer})
                return orig_check(*a, **kw)
            code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "validate_coordinator_transcript", side_effect=add_peer_after_plan))
            self.assertEqual((code, self.assert_real_stdout(out), self.delivered()), (0, ([], {"version": 1, "ok": True, "done": 0}), []), out + err)
            self.assertIn("t1d7", err)

        with self.subTest(case="detached child refuses when a second fallback candidate appears after planning"):
            sole = agent("t1d7", 6303, status_state="idle")
            self.write_state({"t1d7": sole})
            orig_start = role_set.start_notice_send
            def add_peer(*a, **kw):
                self.write_state({"t1d7": sole, "t1e2": peer})
                return orig_start(*a, **kw)
            code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "start_notice_send", side_effect=add_peer))
            actions, _ = self.assert_real_stdout(out)
            self.assertEqual((code, [a["action"] for a in actions]), (0, ["role_models"]), out + err)
            result = self.wait_result(actions[0]["result"])
            self.assertEqual((result["ok"], result["outcome"], bool(result.get("error")), self.sends()),
                             (False, "not_delivered", True, []), out + err)
            # The refused notice was not sent: with the peer gone, the next Start plans it again.
            self.write_state({"t1d7": sole})
            dry = json.loads(self.run_helper(payload, dry_run=True).stdout.strip())
            self.assertTrue(dry["role_models"], dry)

    @full_edition
    def test_a_fallback_coordinator_that_changes_before_the_stage_gets_nothing(self):
        space = "sp-unlabeled"
        payload = {"version": 1, "space": space, "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"}}}
        self.write_claude_transcript(6201, "sess-6201", 14662, 300000, 0)
        cwd = self.work_cwd
        for label, patch in (
                ("terminal pid", {"pid": 6299, "foreground": {"pid": 6299, "name": "claude", "cwd": cwd}}),
                ("foreground pid", {"foreground": {"pid": 6298, "name": "claude", "cwd": cwd}}),
                ("foreground program", {"foreground": {"pid": 6201, "name": "node", "cwd": cwd}})):
            # After the plan: each later read sees the change. At the last read: only the read of the stage
            # connection, directly before the typing, sees it.
            for when, change in (("after the plan", {"mutations": {"t1d7": [patch]}}),
                                 ("at the last read", {"stage_patches": {"t1d7": patch}})):
                with self.subTest(case=f"{label} {when}"):
                    t1d7 = self.term("t1d7", "tb-first", space=space, app="claude-code", status_state="idle", pid=6201,
                                     fg_name="claude", where="tenant-herdr / 1")
                    self.write_state({"t1d7": t1d7}, **change)
                    real = self.run_helper(payload)
                    self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout), self.delivered()),
                                     (0, ([], {"version": 1, "ok": True, "done": 0}), []), real.stdout + real.stderr)
                    self.assertIn("t1d7", real.stderr)

    @full_edition
    def test_start_types_nothing_when_a_handoff_command_is_already_in_the_input(self):
        payload = {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"}}}
        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        coord = self.term("t33", "tb-coord", app="claude-code", status_state="idle", role="coordinator", pid=5104, fg_name="claude")
        # The second form is the command of Pi and agy. An owner draft before the command and the wrap of the box keep it.
        for draft in ("/tenantext:handoff_coordinator claude claude-opus-5-6 max ",
                      "owner note first /handoff_coordinator pi sol high "):
            with self.subTest(draft=draft):
                self.write_state({"t33": coord}, screens={"t33": {"input": draft}})
                real = self.run_helper(payload)
                self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout), self.delivered()),
                                 (0, ([], {"version": 1, "ok": True, "done": 0}), []), real.stdout + real.stderr)
                self.assertIn("already in the input", real.stderr)

    @full_edition
    def test_start_types_nothing_when_the_input_cannot_be_read_safely(self):
        payload = {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"}}}
        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        coord = self.term("t33", "tb-coord", app="claude-code", status_state="idle", role="coordinator", pid=5104, fg_name="claude")
        rule = "\u2500" * 40
        # Pi scrolled its editor: the command is in a row above the visible rows, and the top rule says so.
        scrolled = "\n".join(["Pi transcript", "\u2500" * 17 + " \u2191 2 more " + "\u2500" * 13,
                              "  draft row three", "  draft row four", rule, "  sol \u00b7 idle"])
        for case, screen in (("an incomplete screen", {"complete": False}),
                             ("no input box", {"text": "\u23fa Done.\n\u276f \n  claude-opus-5-6 \u00b7 idle"}),
                             ("a scroll marker over a hidden command", {"text": scrolled})):
            with self.subTest(case=case):
                self.write_state({"t33": coord}, screens={"t33": screen})
                real = self.run_helper(payload)
                self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout), self.delivered()),
                                 (0, ([], {"version": 1, "ok": True, "done": 0}), []), real.stdout + real.stderr)
                self.assertIn("type this command yourself", real.stderr)

    def test_a_stage_whose_read_back_does_not_show_the_command_is_not_staged(self):
        # The stage does not depend on the harness: a Pi coordinator over the token limit, in each edition.
        payload = {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "codex/sol", "thinking": "high"}}}
        self.write_state({"t33": self.term("t33", "tb-coord", app="pi", status_state="idle", role="coordinator",
                                           pid=5104, fg_name="pi")}, screens={"t33": {"no_echo": True}})
        tokens = role_set.HANDOFF_TOKEN_LIMIT + 1
        code, out, err = self.run_inprocess(payload, mock.patch.object(role_set, "STAGE_ECHO_SECONDS", 0.5),
                                            mock.patch.object(role_set, "coordinator_context",
                                                              return_value=(self.state_path, tokens)))
        actions, last = self.assert_action_fail(code, out, done=0)
        self.assertEqual(actions, [], out + err)
        self.assertIn("look at the coordinator terminal t33", last["error"])
        # One write, and no second one in the same run.
        self.assert_staged("t33", ["/handoff_coordinator", "pi", role_set.CODEX_MODELS["codex/sol"], "high"])

    def stage_case(self, **state):
        """A coordinator t33 at its prompt above 200000 tokens, the state of the fake `hc`, and the payload of a run."""
        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        self.write_state({"t33": self.term("t33", "tb-coord", app="claude-code", status_state="idle", role="coordinator",
                                           pid=5104, fg_name="claude")}, **state)
        return {"version": 1, "space": "sp-demo", "roles": {"coordinator": {"model": "claude/opus", "thinking": "max"}}}

    @full_edition
    def test_a_refusal_of_hc_type_types_nothing_by_another_path(self):
        # blocked is a refusal of the run (exit 1); a status that changed after the last read of the helper, checked by
        # the core as it types, and a held draft of an earlier `hc type` are skips (exit 0).
        for case, state, failed in (
                ("blocked", {"type_errors": {"t33": ["blocked", 9]}}, True),
                ("a turn starts after the last read", {"type_patches": {"t33": {"status": {"app": "claude-code",
                                                                                           "state": "working"}}}}, False),
                ("a held draft", {"type_errors": {"t33": ["draft_present", 13]}}, False)):
            with self.subTest(case=case):
                real = self.run_helper(self.stage_case(**state))
                if failed:
                    self.assert_action_fail(real.returncode, real.stdout, done=0)
                else:
                    self.assertEqual((real.returncode, self.assert_real_stdout(real.stdout)),
                                     (0, ([], {"version": 1, "ok": True, "done": 0})), real.stdout + real.stderr)
                self.assertEqual((len(self.type_calls()), self.delivered()), (1, []))

    @full_edition
    def test_a_core_without_hc_type_stages_by_the_viewer_method(self):
        real = self.run_helper(self.stage_case(type_errors={"t33": ["needs_update", 1]}))
        actions, last = self.assert_real_stdout(real.stdout)
        self.assertEqual((real.returncode, last), (0, {"version": 1, "ok": True, "done": 1}), real.stdout + real.stderr)
        self.assertEqual([(a["action"], a.get("method"), bool(a.get("detail"))) for a in actions],
                         [("handoff_staged", "viewer", True)])
        self.assert_staged("t33", ["/tenantext:handoff_coordinator", "claude", "claude-opus-5-6", "max"])
        self.assertEqual((len(self.type_calls()), self.typed("hc type")), (1, []))

    @full_edition
    def test_an_hc_without_the_subcommand_type_stages_by_the_viewer_method(self):
        # The core names type_draft in its hello, but this hc refuses the word type (usage, exit 2): the CLI alone
        # decides, by a check that types nothing.
        real = self.run_helper(self.stage_case(cli_no_type=True))
        actions, last = self.assert_real_stdout(real.stdout)
        self.assertEqual((real.returncode, last), (0, {"version": 1, "ok": True, "done": 1}), real.stdout + real.stderr)
        self.assertEqual([(a["action"], a.get("method")) for a in actions], [("handoff_staged", "viewer")])
        self.assert_staged("t33", ["/tenantext:handoff_coordinator", "claude", "claude-opus-5-6", "max"])
        self.assertEqual(len([c for c in self.type_calls() if "--help" not in c]), 1, self.type_calls())

    @full_edition
    def test_an_uncertain_hc_type_reply_types_nothing_more(self):
        # unavailable can come after the core typed the text: a second `hc type` or the viewer method could double it.
        real = self.run_helper(self.stage_case(type_errors={"t33": ["unavailable", 5]}))
        self.assert_action_fail(real.returncode, real.stdout, done=0)
        self.assertEqual((len(self.type_calls()), self.delivered()), (1, []))

    def test_coordinator_tokens_rejects_extra_args_and_handles_failures_and_deadline(self):
        for bad_args in (["--coordinator-tokens", "--dry-run"], ["--coordinator-tokens", "sp-1"], ["--models", "--coordinator-tokens"]):
            with self.subTest(args=bad_args):
                self.assert_bad_input(self.run_raw(bad_args))

        def assert_tokens_fail(code, stdout_text, detail=""):
            lines = stdout_text.strip().splitlines()
            self.assertEqual((code, len(lines)), (1, 1), detail or stdout_text)
            out = json.loads(lines[0])
            self.assertEqual((out["version"], out["ok"]), (1, False))
            self.assertTrue(isinstance(out.get("error"), str) and out["error"])
            self.assertNotIn("spaces", out)

        with self.subTest(case="hc ls error exits 1"):
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump({"terminals": {}, "ls_reply": {"error": {"kind": "failed"}}}, f)
            proc = self.run_raw(["--coordinator-tokens"])
            assert_tokens_fail(proc.returncode, proc.stdout, proc.stdout + proc.stderr)

        with self.subTest(case="hc get error exits 1"):
            self.write_state({"t1": self.term("t1", "tb-1")})
            out_buf, err_buf, code = io.StringIO(), io.StringIO(), 0
            orig_hc = role_set.hc
            def fail_get(*args, **kw):
                if args and args[0] == "get":
                    return 1, {"error": {"kind": "io_error"}}, "boom"
                return orig_hc(*args, **kw)
            with contextlib.ExitStack() as stack:
                for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                            mock.patch.object(role_set, "hc", side_effect=fail_get),
                            contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf)):
                    stack.enter_context(ctx)
                try:
                    role_set.main(["--coordinator-tokens"])
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
            assert_tokens_fail(code, out_buf.getvalue(), out_buf.getvalue() + err_buf.getvalue())

        with self.subTest(case="malformed hc ls terminal list exits 1"):
            for bad_reply in ({}, {"terminals": None}, {"terminals": "bad"}, {"terminals": ["t1"]}, {"terminals": [{}]}):
                with open(self.state_path, "w", encoding="utf-8") as f:
                    json.dump({"terminals": {}, "ls_reply": bad_reply}, f)
                proc = self.run_raw(["--coordinator-tokens"])
                assert_tokens_fail(proc.returncode, proc.stdout, proc.stdout + proc.stderr)

        with self.subTest(case="deadline exceeded exits 1"):
            self.write_state({"t1": self.term("t1", "tb-1")})
            out_buf, err_buf, code = io.StringIO(), io.StringIO(), 0
            with contextlib.ExitStack() as stack:
                for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                            mock.patch.object(role_set, "COORDINATOR_TOKENS_LIMIT_SECONDS", 0),
                            contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf)):
                    stack.enter_context(ctx)
                try:
                    role_set.main(["--coordinator-tokens"])
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
            assert_tokens_fail(code, out_buf.getvalue(), out_buf.getvalue() + err_buf.getvalue())

        with self.subTest(case="deadline expiring during transcript scan fails without partial success"):
            if not shipped("claude"):
                self.skipTest("the core reads no transcript of Claude Code")
            # Write a fast first space and a >1024-line second transcript so the deadline expires inside the scan.
            self.write_claude_transcript(6300, "sess-fast", 50000, 0, 0)
            sdir = os.path.join(self.home, ".claude", "sessions")
            pdir = os.path.join(self.home, ".claude", "projects", "-work-demo")
            os.makedirs(sdir, exist_ok=True)
            os.makedirs(pdir, exist_ok=True)
            with open(os.path.join(sdir, "6301.json"), "w", encoding="utf-8") as f:
                json.dump({"pid": 6301, "sessionId": "sess-slow-scan", "cwd": self.work_cwd}, f)
            slow_path = os.path.join(pdir, "sess-slow-scan.jsonl")
            with open(slow_path, "w", encoding="utf-8") as f:
                row = json.dumps({"type": "assistant", "message": {"role": "assistant", "usage": {"input_tokens": 12345}}}) + "\n"
                for _ in range(1100):
                    f.write(row)
            t1 = self.term("t1", "tb-1", space="sp-a", app="claude-code", status_state="idle", role="coordinator", pid=6300, fg_name="claude")
            t2 = self.term("t2", "tb-1", space="sp-b", app="claude-code", status_state="idle", role="coordinator", pid=6301, fg_name="claude")
            self.write_state({"t1": t1, "t2": t2})

            now = [1000.0]
            real_open = open
            slow_real = os.path.realpath(slow_path)

            class AdvancingReader:
                def __init__(self, fp):
                    self._fp = fp

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return self._fp.__exit__(*exc)

                def __iter__(self):
                    for line in self._fp:
                        yield line
                        now[0] = 1000.0 + role_set.COORDINATOR_TOKENS_LIMIT_SECONDS + 1.0

            def fake_open(file, *args, **kwargs):
                fp = real_open(file, *args, **kwargs)
                if isinstance(file, (str, os.PathLike)) and os.path.realpath(file) == slow_real:
                    return AdvancingReader(fp)
                return fp

            out_buf, err_buf, code = io.StringIO(), io.StringIO(), 0
            with contextlib.ExitStack() as stack:
                for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                            mock.patch.object(role_set, "open", side_effect=fake_open, create=True),
                            mock.patch.object(role_set.time, "monotonic", side_effect=lambda: now[0]),
                            contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf)):
                    stack.enter_context(ctx)
                try:
                    role_set.main(["--coordinator-tokens"])
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
            assert_tokens_fail(code, out_buf.getvalue(), out_buf.getvalue() + err_buf.getvalue())

    def write_agy_transcript(self, agy_home, conv_id, rows):
        tdir = os.path.join(agy_home, "brain", conv_id, ".system_generated", "logs")
        os.makedirs(tdir, exist_ok=True)
        path = os.path.join(tdir, "transcript.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        return path

    def write_proc_entry(self, proc_root, agy_home, pid, comm, *, ppid=1, lock_ids=(), children=None, extra_fds=()):
        pdir = os.path.join(proc_root, str(pid))
        fd_dir = os.path.join(pdir, "fd")
        os.makedirs(fd_dir, exist_ok=True)
        with open(os.path.join(pdir, "comm"), "w", encoding="utf-8") as f:
            f.write(comm + "\n")
        with open(os.path.join(pdir, "stat"), "w", encoding="utf-8") as f:
            f.write(f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 {pid * 10}\n")
        p_dir = os.path.join(agy_home, "presence")
        os.makedirs(p_dir, exist_ok=True)
        fd_num = 10
        for conv_id in lock_ids:
            lock_path = os.path.join(p_dir, f"{conv_id}.lock")
            with open(lock_path, "w", encoding="utf-8"):
                pass
            os.symlink(lock_path, os.path.join(fd_dir, str(fd_num)))
            fd_num += 1
        for target in extra_fds:
            os.symlink(target, os.path.join(fd_dir, str(fd_num)))
            fd_num += 1
        if children is not None:
            tdir = os.path.join(pdir, "task", str(pid))
            os.makedirs(tdir, exist_ok=True)
            with open(os.path.join(tdir, "children"), "w", encoding="utf-8") as f:
                f.write(" ".join(str(c) for c in children))

    def run_coordinator_tokens_inprocess(self, *patches):
        with open(self.log_path, "w", encoding="utf-8"):
            pass
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.ExitStack() as stack:
            for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                        mock.patch.object(role_set.spawn, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir),
                        *patches, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
                stack.enter_context(ctx)
            try:
                role_set.main(["--coordinator-tokens"])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    @full_edition
    def test_agy_coordinator_with_single_presence_lock_counts_transcript(self):
        proc_root = os.path.join(self.root, "proc")
        agy_home = os.path.join(self.root, "agy-state-tokens")
        self.write_agy_transcript(agy_home, "conv-explicit", [
            {"type": "USER_INPUT", "status": "DONE", "content": "hi"},
            {"type": "PLANNER_RESPONSE", "status": "DONE", "input_tokens": 1000, "cache_read_tokens": 5000},
            {"type": "PLANNER_RESPONSE", "status": "DONE", "input_tokens": 2858, "cache_read_tokens": 234915, "output_tokens": 900},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "input_tokens": 999, "cache_read_tokens": 1},
        ])
        self.write_agy_transcript(agy_home, "conv-fallback", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "input_tokens": 0, "cache_read_tokens": 0},
        ])
        self.write_proc_entry(proc_root, agy_home, 7000, "bash", children=[7001])
        self.write_proc_entry(proc_root, agy_home, 7001, "agy", ppid=7000, lock_ids=("conv-explicit",))
        self.write_proc_entry(proc_root, agy_home, 7002, "python3", ppid=7001)
        self.write_proc_entry(proc_root, agy_home, 7100, "bash", children=[7101])
        self.write_proc_entry(proc_root, agy_home, 7101, "agy", ppid=7100, lock_ids=("conv-fallback",))

        # The explicit coordinator has a tool child in the foreground (the agy child of the terminal PID gives the
        # lock); a fallback coordinator needs the agy program itself in the foreground (FALLBACK_FOREGROUND).
        exp = self.term("t81", "tb-agy-exp", space="sp-agy-explicit", app="antigravity", status_state="done",
                        role="coordinator", pid=7000, fg_pid=7002, fg_name="python3", where="exp / 2")
        fb = self.term("t82", "tb-agy-fb", space="sp-agy-fallback", app="antigravity", status_state="idle",
                       pid=7100, fg_pid=7101, fg_name="agy", where="proj / 1")
        self.write_state({"t81": exp, "t82": fb})

        code, out, err = self.run_coordinator_tokens_inprocess(
            mock.patch.object(role_set, "PROC_ROOT", proc_root),
            mock.patch.object(role_set, "AGY_HOME", agy_home),
        )
        self.assertEqual((code, json.loads(out.strip())), (0, {
            "version": 1,
            "ok": True,
            "spaces": {
                "sp-agy-explicit": 237773,
                "sp-agy-fallback": 0,
            },
        }), out + err)
        self.assert_no_mutation()

    def test_a_verified_agy_process_of_another_name_gives_its_transcript(self):
        proc_root, agy_home = os.path.join(self.root, "proc"), os.path.join(self.root, "agy-state-alias")
        path = self.write_agy_transcript(agy_home, "conv-alias", [])
        self.write_proc_entry(proc_root, agy_home, 7300, "antigravity-cli", lock_ids=("conv-alias",))
        with mock.patch.multiple(role_set, PROC_ROOT=proc_root, AGY_HOME=agy_home):
            self.assertEqual(role_set.agy_transcript({"pid": 7300}, verified=True), path)

    def test_agy_coordinator_without_unique_presence_lock_returns_null(self):
        proc_root = os.path.join(self.root, "proc")
        agy_home = os.path.join(self.root, "agy-state-nolock")
        self.write_agy_transcript(agy_home, "conv-a", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "input_tokens": 50000, "cache_read_tokens": 10000},
        ])
        self.write_agy_transcript(agy_home, "conv-b", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "input_tokens": 80000, "cache_read_tokens": 20000},
        ])
        other_lock = os.path.join(self.root, "conv-a.lock")
        with open(other_lock, "w", encoding="utf-8"):
            pass
        self.write_proc_entry(proc_root, agy_home, 1, "init", ppid=0)
        self.write_proc_entry(proc_root, agy_home, 7200, "bash", children=[7201])
        self.write_proc_entry(proc_root, agy_home, 7201, "agy", ppid=7200, extra_fds=(other_lock,))
        self.write_proc_entry(proc_root, agy_home, 7210, "bash", children=[7202])
        self.write_proc_entry(proc_root, agy_home, 7202, "agy", ppid=7210, lock_ids=("conv-a", "conv-b"))
        self.write_proc_entry(proc_root, agy_home, 7220, "bash", children=[7203])
        self.write_proc_entry(proc_root, agy_home, 7203, "agy", ppid=7220, lock_ids=("conv-missing",))
        self.write_proc_entry(proc_root, agy_home, 7240, "bash", children=[])
        self.write_proc_entry(proc_root, agy_home, 7999, "bash", children=[7241])
        self.write_proc_entry(proc_root, agy_home, 7241, "agy", ppid=7999, lock_ids=("conv-a",))

        self.write_state({
            "t91": self.term("t91", "tb-1", space="sp-no-lock", app="antigravity", status_state="idle",
                             role="coordinator", pid=7200, fg_pid=7201, fg_name="agy"),
            "t92": self.term("t92", "tb-1", space="sp-two-locks", app="antigravity", status_state="idle",
                             role="coordinator", pid=7210, fg_pid=7202, fg_name="agy"),
            "t93": self.term("t93", "tb-1", space="sp-no-transcript", app="antigravity", status_state="idle",
                             role="coordinator", pid=7220, fg_pid=7203, fg_name="agy"),
            "t95": self.term("t95", "tb-1", space="sp-foreign-fg", app="antigravity", status_state="idle",
                             role="coordinator", pid=7240, fg_pid=7241, fg_name="agy"),
        })
        code, out, err = self.run_coordinator_tokens_inprocess(
            mock.patch.object(role_set, "PROC_ROOT", proc_root),
            mock.patch.object(role_set, "AGY_HOME", agy_home),
        )
        self.assertEqual((code, json.loads(out.strip())), (0, {
            "version": 1,
            "ok": True,
            "spaces": {
                "sp-foreign-fg": None,
                "sp-no-lock": None,
                "sp-no-transcript": None,
                "sp-two-locks": None,
            },
        }), out + err)
        self.assert_no_mutation()

        with self.subTest(case="missing proc root gives null"):
            self.write_proc_entry(proc_root, agy_home, 7230, "bash", children=[7204])
            self.write_proc_entry(proc_root, agy_home, 7204, "agy", ppid=7230, lock_ids=("conv-a",))
            self.write_state({
                "t94": self.term("t94", "tb-1", space="sp-no-proc", app="antigravity", status_state="idle",
                                 role="coordinator", pid=7230, fg_pid=7204, fg_name="agy"),
            })
            code, out, err = self.run_coordinator_tokens_inprocess(
                mock.patch.object(role_set, "PROC_ROOT", os.path.join(self.root, "no-proc")),
                mock.patch.object(role_set, "AGY_HOME", agy_home),
            )
            self.assertEqual((code, json.loads(out.strip())), (0, {
                "version": 1,
                "ok": True,
                "spaces": {"sp-no-proc": None},
            }), out + err)
            self.assert_no_mutation()


    # The model table of the owner in the window "Role models" (SPAWN.md, "Role set launch"): table labels, old labels
    # that follow a row, and the launch of both with the active account of the row.
    def example_table(self, *, active_codex="2", login=True):
        """model-table.example.json with models of fixed labels in its rows: deep (claude/opus), quick (codex/astra, two
        accounts), gateway-quick (google/neon, levels low to high), slug (agy/neon, levels low to high), agy-opus
        (agy/opus, levels low and medium), and two rows with the model of claude/fable."""
        with open(os.path.join(os.path.dirname(SCRIPTS), "model-table.example.json"), encoding="utf-8") as f:
            table = json.load(f)
        # The example of the skill holds Pi rows only; the rows of claude and agy are the fixture of these tests.
        table["rows"].insert(0, {"alias": "deep", "also": ["deep-claude"], "harness": "claude", "family": "claude",
                                 "accounts": {"1": {"model": "<model-id>"}, "2": {"model": "<model-id>"}},
                                 "thinking": ["low", "medium", "high", "xhigh", "max"]})
        table["rows"].append({"alias": "slug", "also": [], "harness": "agy", "family": "antigravity",
                              "accounts": {"antigravity": {"model": "<agy-slug>-<level>"}},
                              "thinking": ["low", "medium", "high"]})
        rows = {r["alias"]: r for r in table["rows"]}
        for entry in rows["deep"]["accounts"].values():
            entry["model"] = "claude-opus-5-6"
        rows["quick"]["accounts"]["1"]["model"] = "openai-codex/gpt-6.3-astra"
        rows["quick"]["accounts"]["2"] = {"model": "openai-codex-2/gpt-6.3-astra", **({} if login else {"login": False})}
        rows["gateway-quick"]["accounts"]["gateway"]["model"] = "google-ai-ultra/gemini-4-neon"
        rows["slug"]["accounts"]["antigravity"]["model"] = "gemini-4-neon-<level>"
        table["rows"].append({"alias": "agy-opus", "harness": "agy", "family": "antigravity",
                              "thinking": ["low", "medium"],
                              "accounts": {"antigravity": {"model": "claude-opus-5-5-<level>"}}})
        table["rows"] += [{"alias": alias, "also": [], "harness": "claude", "family": "claude",
                           "accounts": {"1": {"model": "claude-fable-5-2"}}, "thinking": ["low", "medium", "high"]}
                          for alias in ("fable-a", "fable-b")]
        table["active"] = {"claude": "2", "codex": active_codex}
        return table

    def write_table(self, table):
        path = os.path.join(self.env["XDG_CONFIG_HOME"], "herdr-skill", "model-table.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(table if isinstance(table, str) else json.dumps(table))
        return path

    def run_main(self, argv, *patches):
        """role_set.main(argv) in this process with the state of the test and `patches`: (exit code, the JSON lines of
        stdout, stderr)."""
        with open(self.log_path, "w", encoding="utf-8"): pass
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.ExitStack() as stack:
            for ctx in (mock.patch.dict(os.environ, self.env, clear=True),
                        mock.patch.object(role_set.spawn, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "STATE_DIR", self.state_dir),
                        mock.patch.object(role_set.spawn._common, "MACHINE_CATALOG", self.env["HERDR_SKILL_RESOURCES"]),
                        *patches, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
                stack.enter_context(ctx)
            try: role_set.main(argv)
            except SystemExit as exc: code = exc.code if isinstance(exc.code, int) else 1
        return code, [json.loads(line) for line in out.getvalue().splitlines() if line.strip()], err.getvalue()

    def read_with_table(self, table, read):
        """`read()` with the model table `table` as the table of the readers of spawn.py (spawn.TABLE)."""
        with mock.patch.object(role_set.spawn, "TABLE", role_set.model_table.parse(json.dumps(table), "table")):
            return read()

    def final(self, table, inputs):
        """The final launch (harness, account, model ID, level) of role inputs that a reader gave, as spawn.py
        normalizes them."""
        return self.read_with_table(table, lambda: role_set.spawn.effective(role_set.model_table.normalize_inputs(
            role_set.spawn.TABLE, inputs)))

    @full_edition
    def test_old_labels_follow_one_row_of_the_table_at_each_level_that_the_row_lists(self):
        table = self.example_table(login=True)
        self.write_table(table)
        self.write_listing([("github-copilot", "gpt-6-sol")])
        code, lines, err = self.run_main(["--models"])
        self.assertEqual(code, 0, err)
        labels = lines[0]["table"]["labels"]
        self.assertEqual(set(labels), {label for keys in role_set.ROLE_MODELS.values() for label in keys})
        # (label, level, the row that it follows or None, its launch now: account, model, level; else the exact model)
        for label, level, row, launch in (
                ("claude/opus", "xhigh", "table/claude/deep", ("2", "claude-opus-5-6", "xhigh")),
                ("claude/opus", None, "table/claude/deep", ("2", "claude-opus-5-6", None)),
                ("codex/astra", "medium", "table/pi/quick", ("2", "openai-codex-2/gpt-6.3-astra", "medium")),
                ("google/neon", "low", "table/pi/gateway-quick", ("gateway", "google-ai-ultra/gemini-4-neon", "low")),
                ("google/neon", "xhigh", None, "google-ai-ultra/gemini-4-neon"),  # the row lists no xhigh
                ("agy/neon", None, "table/agy/slug", ("antigravity", "gemini-4-neon-high", "high")),  # default effort
                ("agy/neon", "xhigh", None, "gemini-4-neon-xhigh"),
                ("agy/helium", "medium", None, "gemini-helium-medium"),
                # agy/opus has the default effort medium and the levels low to high.
                ("agy/opus", None, "table/agy/agy-opus", ("antigravity", "claude-opus-5-5-medium", "medium")),
                ("claude/fable", "high", None, "claude-fable-5-2"),  # two rows have its model
                ("codex/sol", "high", None, "openai-codex/gpt-6.2-sol")):  # no row
            with self.subTest(label=label, level=level):
                spec = {"model": label, **({"thinking": level} if level else {})}
                code, lines, err = self.run_main(["--set", json.dumps({"version": 1, "space": "sp-empty",
                                                                       "roles": {"worker": spec}}), "--dry-run"])
                self.assertEqual(code, 0, err)
                out = lines[0]
                model = self.read_with_table(
                    table, lambda: role_set.spawn.notice_roles(out["role_models_text"])["worker"]["model"])
                got = out["table_roles"].get("worker")
                if row is None:
                    self.assertEqual((got, model), (None, launch))
                else:
                    self.assertEqual((got["label"], got["saved"], (got["account"], got["model"], got["thinking"])),
                                     (row, label, launch))
                    self.assertEqual(model, got["name"])
                # The `labels` field of --models gives the same rule as the launch.
                entry = labels[label]
                self.assertEqual(entry["row"] if level is None or level in entry["levels"] else None, row)
        self.assertTrue(all(name in labels["claude/fable"]["cause"] for name in ("fable-a", "fable-b")))

    def test_a_table_label_that_cannot_start_refuses_the_set_before_anything_starts(self):
        space = "sp-demo"
        self.write_state({"t12": self.term("t12", role_tab(space, "worker"))})
        table = self.example_table()
        table["rows"].append({"alias": "local x", "harness": "pi", "family": "local",
                              "accounts": {"local": {"model": "local/x"}}, "thinking": ["low"]})
        for case, written, roles in (
                ("no table file", None, {"worker": {"model": "table/pi/quick", "thinking": "low"}}),
                ("table not valid", '{"rows": [{"alias": "x"}]}', {"worker": {"model": "table/pi/quick"}}),
                ("no such row", table, {"worker": {"model": "table/pi/nosuch"}}),
                ("row of another harness", table, {"worker": {"model": "table/agy/quick"}}),
                ("a row whose name has no label shape", table, {"worker": {"model": "table/pi/local x"}}),
                ("level that the row does not list", table, {"worker": {"model": "table/agy/slug", "thinking": "xhigh"}}),
                ("agy row with no level", table, {"worker": {"model": "table/agy/slug"}}),
                ("account with a table label", table, {"reviewer": {"model": "table/claude/deep", "account": "2"}})):
            with self.subTest(case=case):
                path = os.path.join(self.env["XDG_CONFIG_HOME"], "herdr-skill", "model-table.json")
                if written is None:
                    with contextlib.suppress(FileNotFoundError): os.remove(path)
                else:
                    self.write_table(written)
                for dry in (True, False):
                    self.assert_bad_input(self.run_helper({"version": 1, "space": space, "roles": roles}, dry_run=dry))

    def pi_coordinator(self, tokens=None):
        """(terminal, patch): a Pi coordinator t33 at its prompt, and the patch of its context for a run in this
        process: `tokens` input tokens (above HANDOFF_TOKEN_LIMIT: a planned handoff), or None (unknown: no handoff)."""
        term = self.term("t33", "tb-coord", app="pi", status_state="done", role="coordinator", pid=5104, fg_name="pi")
        context = (self.state_path, tokens) if tokens is not None else (None, None)
        return term, mock.patch.object(role_set, "coordinator_context", return_value=context)

    def test_a_row_of_a_harness_outside_the_kit_edition_is_not_offered_and_starts_nothing(self):
        # The core edition starts pi only (_common.EDITION_HARNESSES; here set so in each kit edition). --models gives
        # no row of claude or agy, and a payload with the label of such a row is bad input before any send or launch:
        # also a choice that goes only into the role models notice (a reviewer slot) or the handoff text (the
        # coordinator). spawn.py refuses a Claude account before it imports harness_claude, which that edition leaves
        # out.
        space = "sp-demo"
        table = self.example_table()
        self.write_table(table)
        self.write_listing([("google-ai-ultra", "gemini-4-neon"), ("openai-codex-2", "gpt-6.3-astra")])
        # The edition sets the fixed labels at import: load role_set again as the core edition, and again at the end.
        with mock.patch.object(role_set.spawn._common, "EDITION_HARNESSES", ("pi",)):
            importlib.reload(role_set)
        self.addCleanup(importlib.reload, role_set)
        core = (mock.patch.object(role_set.spawn._common, "EDITION_HARNESSES", ("pi",)),)
        coordinator, context = self.pi_coordinator(role_set.HANDOFF_TOKEN_LIMIT + 1)
        terminals = {"t33": coordinator, "t12": self.term("t12", role_tab(space, "worker")),
                     "t13": self.term("t13", role_tab(space, "reviewer"))}
        with self.subTest(case="--models"):
            code, lines, err = self.run_main(["--models"], *core)
            got = lines[0]["table"]
            self.assertEqual((code, {r["harness"] for r in got["rows"] + got["left_out"]}), (0, {"pi"}), err)
            self.assertIn("table/pi/quick", [r["label"] for r in got["rows"]])
            self.assertEqual({"pi"}, {entry["harness"] for entry in got["labels"].values()})
            # The active accounts are a saved setting: the answer gives the map of the file as it is.
            self.assertEqual(table["active"], got["active"])
        pi = {"model": "table/pi/quick", "thinking": "medium"}
        for case, roles in (("a launch of a claude row", {"worker": {"model": "table/claude/deep", "thinking": "high"}}),
                            ("a launch of an agy row", {"worker": {"model": "table/agy/slug", "thinking": "medium"}}),
                            ("an agy row in a reviewer slot: the notice only",
                             {"worker": pi, "reviewer2": {"model": "table/agy/slug", "thinking": "low"}}),
                            ("a claude row for the coordinator: the handoff text only",
                             {"coordinator": {"model": "table/claude/deep", "thinking": "high"}, "worker": pi})):
            for dry in (True, False):
                with self.subTest(case=case, dry_run=dry):
                    self.write_state(dict(terminals))
                    argv = ["--set", json.dumps({"version": 1, "space": space, "roles": roles})]
                    code, lines, err = self.run_main(argv + (["--dry-run"] if dry else []), *core, context)
                    self.assertEqual((code, [line["ok"] for line in lines], self.calls()),
                                     (role_set.EXIT["invalid"], [False], []), lines)
        with self.subTest(case="a launch of a pi row starts"):
            self.write_state(dict(terminals))
            argv = ["--set", json.dumps({"version": 1, "space": space, "roles": {"worker": pi}})]
            code, lines, err = self.run_main(argv, *core)
            self.assertEqual((code, [t for _, t, _ in self.sends() if t != "t33"]), (0, ["t12"]), lines)
        with self.subTest(case="a claude account in spawn.py"), contextlib.ExitStack() as stack:
            for ctx in (*core, mock.patch.dict(sys.modules, {"harness_claude": None}),
                        mock.patch.object(role_set.spawn.shutil, "which", return_value=None),
                        contextlib.redirect_stderr(io.StringIO())):
                stack.enter_context(ctx)
            with self.assertRaises(SystemExit) as refused:
                role_set.spawn.check_account_program("2")
            self.assertEqual(refused.exception.code, role_set.spawn.EXIT["invalid"])

    @full_edition
    def test_a_launch_that_the_table_refuses_refuses_the_whole_run_before_the_first_launch(self):
        space = "sp-demo"
        terminals = {"t12": self.term("t12", role_tab(space, "worker")), "t13": self.term("t13", role_tab(space, "reviewer"))}
        self.write_listing([("google-ai-ultra", "gemini-4-neon"), ("openai-codex-2", "gpt-6.3-astra")])
        worker = {"worker": {"model": "google/neon", "thinking": "low"}}  # the first launch: no refusal of its own
        # (case, table, reviewer choice, a marker of the refusal, whether start_refusal of the dry run has it: the dry
        # run checks the table, the account and the program, not the listing of Pi)
        for case, table, reviewer, marker, dry_has_it in (
                ("bad active account", self.example_table(login=False), {"model": "codex/astra", "thinking": "medium"},
                 "login", True),
                ("no program claude2", self.example_table(), {"model": "claude/opus", "thinking": "high"}, "claude2",
                 True),
                ("pi lists no model of account 1", self.example_table(active_codex="1"),
                 {"model": "table/pi/quick", "thinking": "medium"}, "openai-codex", False),
                # Old labels that start without the table: only the table fault refuses them.
                ("table not valid, old labels only", '{"rows": [{"alias": "x"}]}', {"model": "google/neon"}, "valid",
                 True)):
            with self.subTest(case=case):
                self.write_table(table)
                self.write_state(dict(terminals))
                payload = {"version": 1, "space": space, "roles": dict(worker, reviewer=reviewer)}
                dry = self.run_helper(payload, dry_run=True)
                refusal = json.loads(dry.stdout)["start_refusal"]
                real = self.run_helper(payload)
                actions, last = self.assert_action_fail(real.returncode, real.stdout, done=0)
                self.assertEqual((actions, self.delivered()), ([], []), real.stdout + real.stderr)
                self.assertEqual((marker in last["error"], marker in (refusal or "")), (True, dry_has_it), last)
        with self.subTest(case="a launch with the table starts the model of the active account"):
            self.write_table(self.example_table())
            self.write_state(dict(terminals))
            real = self.run_helper({"version": 1, "space": space, "roles": dict(
                worker, reviewer={"model": "codex/astra", "thinking": "medium"})})
            self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
            words = [cmd.split() for _, _, cmd in self.sends()]
            models = sorted(w[w.index("--provider") + 1] + "/" + w[w.index("--model") + 1] for w in words)
            self.assertEqual(models, ["google-ai-ultra/gemini-4-neon", "openai-codex-2/gpt-6.3-astra"])

    @full_edition
    def test_a_handoff_target_that_spawn_would_refuse_refuses_the_start_before_the_first_send(self):
        # A valid first worker and a planned handoff: with a model table, the helper resolves the new coordinator as
        # spawn.py will (the listing of Pi or agy too), before it sends anything.
        space = "sp-demo"
        self.write_table(self.example_table())
        self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
        terminals = {"t33": self.term("t33", "tb-coord", app="claude-code", status_state="done", role="coordinator",
                                      pid=5104, fg_name="claude"),
                     "t12": self.term("t12", role_tab(space, "worker"))}
        neon = ("google-ai-ultra", "gemini-4-neon")
        for case, listing, coordinator, starts in (
                ("pi lists no model of the target", [neon], {"model": "table/pi/quick", "thinking": "medium"}, False),
                ("agy lists no slug of the target", [neon], {"model": "table/agy/slug", "thinking": "medium"}, False),
                ("the target is listed", [neon, ("openai-codex-2", "gpt-6.3-astra")],
                 {"model": "table/pi/quick", "thinking": "medium"}, True)):
            with self.subTest(case=case):
                self.write_listing(listing)
                self.write_state(dict(terminals))
                real = self.run_helper({"version": 1, "space": space, "roles": {
                    "coordinator": coordinator, "worker": {"model": "google/neon", "thinking": "low"}}})
                if starts:
                    self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
                    self.assertEqual(([t for _, t, _ in self.sends()], [t for t, _ in self.typed()]),
                                     (["t12"], ["t33"]))
                else:
                    self.assert_action_fail(real.returncode, real.stdout, done=0)
                    self.assertEqual(self.delivered(), [], real.stdout)

    @full_edition
    def test_a_followed_label_starts_the_row_of_its_level_or_nothing(self):
        # (case, table, worker choice, the agy slug or Pi model that starts, or a marker of the refusal)
        space = "sp-demo"
        self.env["FAKE_AGY_MODELS"] = "gemini-4-neon-low,gemini-4-neon-high,gemini-4-neon-xhigh"
        self.write_listing([("openai-codex", "gpt-6.3-astra"), ("openai-codex-2", "gpt-6.3-astra")])

        def agy_row(alias, model, levels, family="antigravity", login=True):
            return {"alias": alias, "harness": "agy", "family": family, "thinking": levels,
                    "accounts": {family: {"model": model, **({} if login else {"login": False})}}}
        # Two rows of one slug pattern at other levels: each level follows its own row; the account of `bad` has no
        # login (the mark is of the account of a family).
        split = {"rows": [agy_row("good", "gemini-4-neon-<level>", ["xhigh"]),
                          agy_row("bad", "gemini-4-neon-<level>", ["low"], family="other", login=False)]}
        unprintable = self.example_table()
        next(r for r in unprintable["rows"] if r["alias"] == "quick")["alias"] = "quick 6"
        for case, table, worker, want in (
                ("the level of a row that starts", split, {"model": "agy/neon", "thinking": "xhigh"},
                 ("starts", "gemini-4-neon-xhigh")),
                ("the level of a row with no login", split, {"model": "agy/neon", "thinking": "low"},
                 ("refuses", "login")),
                # The default effort high of agy/neon is no level of the row: the label keeps its exact slug.
                ("a default effort that the row does not list",
                 {"rows": [agy_row("fixed", "gemini-4-neon-high", ["low"])]}, {"model": "agy/neon"},
                 ("starts", "gemini-4-neon-high")),
                # The only row of codex/astra has a name with no label shape: no fallback to account 1.
                ("a row whose name cannot be a label", unprintable, {"model": "codex/astra", "thinking": "medium"},
                 ("refuses", "shape"))):
            with self.subTest(case=case):
                self.write_table(table)
                ready = {"foreground": {"pid": 4301, "cwd": self.work_cwd, "name": "agy", "argv": ["agy"]},
                         "status": {"app": "antigravity", "state": "idle"}}
                payload = {"version": 1, "space": space, "roles": {"worker": worker}}
                self.write_state({"t12": self.term("t12", role_tab(space, "worker"))})
                dry = self.run_helper(payload, dry_run=True)
                self.assertEqual((dry.returncode, json.loads(dry.stdout)["start_refusal"] is None),
                                 (0, want[0] == "starts"), dry.stdout + dry.stderr)
                self.write_state({"t12": self.term("t12", role_tab(space, "worker"))}, mutations={"t12": [None, ready]})
                real = self.run_helper(payload)
                if want[0] == "refuses":
                    _, last = self.assert_action_fail(real.returncode, real.stdout, done=0)
                    self.assertEqual((want[1] in last["error"], self.delivered()), (True, []), last)
                    continue
                self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
                words = self.sends()[0][2].split()
                self.assertEqual((words[words.index("agy")], words[words.index("--model") + 1]), ("agy", want[1]))

    def spawn_decision(self, table, roles, role="worker", account=None):
        """(exit code, stderr, final launch or None) of the role models check of spawn.py for a pane of `role` with
        no --model and `account`, with `roles` (the role inputs that a reader of a text gave) as the role models in
        force: check_role_models, then check_table_account, as spawn.py main runs them. 0: the pane would start. Each
        program claude<N> is on PATH."""
        opts = {"role": role, "harness": roles[role].get("harness") or "pi", "model": None, "account": account,
                "thinking": None, "interactive": False, "strict": False}
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(role_set.spawn._common, "MACHINE_CATALOG", self.env["HERDR_SKILL_RESOURCES"]), \
                mock.patch.object(role_set.spawn, "TABLE", role_set.model_table.parse(json.dumps(table), "table")), \
                mock.patch.object(role_set.spawn, "role_models_in_force",
                                  return_value={"roles": roles, "kind": "test", "where": "test"}), \
                mock.patch.object(role_set.spawn.shutil, "which", lambda name: f"/bin/{name}"), \
                contextlib.redirect_stderr(err):
            try:
                launch, _ = role_set.spawn.check_role_models(opts, role_set.load_roles_config(), None)
                role_set.spawn.check_table_account(launch, False)
            except SystemExit as exc:
                return exc.code, err.getvalue(), None
        return 0, err.getvalue(), role_set.spawn.effective(launch)

    @full_edition
    def test_a_text_keeps_the_checks_of_the_row_of_its_choice_or_the_start_refuses(self):
        # Each text of the helper (the role models line, the roles= value) as the new coordinator reads it (spawn.py,
        # handoff.py): with the text as its source, spawn.py refuses the worker of a row with no login, as the helper
        # does. A text that drops the row (its exact model ID) would start that worker. Where the line cannot name the
        # row, there is no line, and the Start refuses before the first send.
        import handoff
        space = "sp-demo"
        self.write_listing([("p", "first"), ("p", "second")])

        def row(alias, model, harness="pi", account="only", login=True):
            return {"alias": alias, "harness": harness, "family": "test", "thinking": ["low", "high"],
                    "accounts": {account: {"model": model, **({} if login else {"login": False})}}}
        coordinator = self.term("t33", "tb-coord", app="claude-code", status_state="idle", role="coordinator",
                                fg_name="claude")
        # (case, table, worker choice, whether the dry run gives the role models line and the handoff command)
        for case, table, worker, texts in (
                ("a name that reads back", {"rows": [row("quick", "p/first"), row("safe", "p/second", login=False)]},
                 {"model": "table/pi/safe", "thinking": "low"}, (True, True)),
                # The role models line ends a part at a period and a space: `--model quick.` would read as quick.
                ("a name that ends with a period",
                 {"rows": [row("quick", "p/first"), row("quick.", "p/second", login=False)]},
                 {"model": "table/pi/quick.", "thinking": "low"}, (False, True)),
                # A name of the table that equals the exact model of a label that follows no row: no text reads back.
                ("a name that equals the exact model of the label",
                 {"rows": [row("claude-opus-5-6", "claude-sonnet-5-6", harness="claude", account="2")]},
                 {"model": "claude/opus", "thinking": "high"}, (False, False))):
            with self.subTest(case=case):
                self.write_table(table)
                self.write_state({"t33": coordinator})
                payload = {"version": 1, "space": space, "roles": {
                    "coordinator": {"model": "codex/sol", "thinking": "medium"}, "worker": worker}}
                dry = json.loads(self.run_helper(payload, dry_run=True).stdout)
                line, command = dry["role_models_text"], dry["handoff_command"]
                self.assertEqual((line is not None, command is not None), texts, dry)
                sources = []
                with mock.patch.dict(os.environ, self.env, clear=True):  # handoff.py reads the table of the test
                    if line:
                        sources.append(self.read_with_table(table, lambda: role_set.spawn.notice_roles(line)))
                    if command:
                        value = command.split("roles=", 1)[1]
                        sources.append(self.read_with_table(table, lambda: role_set.spawn.section_roles(
                            handoff.roles_section(handoff.parse_roles(value)))))
                for roles in sources:
                    code, err, _ = self.spawn_decision(table, roles)
                    self.assertEqual((code, "login" in err), (2, True), (roles, err))
                if line:
                    self.assertIsNone(dry["start_refusal"], dry)
                    continue
                self.assertIsNotNone(dry["start_refusal"])
                real = self.run_helper(payload)
                self.assert_action_fail(real.returncode, real.stdout, done=0)
                self.assertEqual(self.delivered(), [], real.stdout)

    @full_edition
    def test_a_choice_that_roles_cannot_hold_skips_the_notice_and_refuses_a_handoff(self):
        # A Copilot ID with a colon: the role models line can hold it, the roles= value and the notice record cannot.
        # With no planned handoff the notice is skipped, as before the model table, and the worker starts.
        space = "sp-demo"
        self.write_table(self.example_table())
        self.write_listing([("github-copilot", "x:y"), ("openai-codex", "gpt-6.2-sol")])
        terminals = {"t33": self.term("t33", "tb-coord", app="claude-code", status_state="done", role="coordinator",
                                      pid=5104, fg_name="claude"),
                     "t12": self.term("t12", role_tab(space, "worker"))}
        payload = {"version": 1, "space": space, "roles": {
            "coordinator": {"model": "codex/sol", "thinking": "medium"}, "worker": {"model": "copilot/x:y",
                                                                                   "thinking": "low"}}}
        for case, handoff in (("no planned handoff", False), ("a planned handoff", True)):
            with self.subTest(case=case):
                if handoff:
                    self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
                self.write_state(dict(terminals))
                dry = json.loads(self.run_helper(payload, dry_run=True).stdout)
                self.assertEqual((dry["handoff"], "x:y" in (dry["start_refusal"] or "")), (handoff, handoff), dry)
                real = self.run_helper(payload)
                if handoff:
                    self.assert_action_fail(real.returncode, real.stdout, done=0)
                    self.assertEqual(self.delivered(), [], real.stdout)
                else:
                    self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
                    self.assertEqual([t for _, t, _ in self.sends()], ["t12"])

    @full_edition
    def test_a_part_that_the_handoff_reader_refuses_changes_no_other_choice(self):
        # A reader of roles= that refuses one part (as the reader of another branch can) refuses that part only: the
        # handoff text is not given, and the refusal names that choice. The notice record is read by spawn.py, not by
        # that reader: the notice keeps the name of each row.
        import handoff
        space = "sp-demo"
        parse_roles = handoff.parse_roles

        def reader(value):
            if "reviewer:pi:safe:medium" in value.split(","):
                raise SystemExit(2)
            return parse_roles(value)
        rows = [{"alias": alias, "harness": "pi", "family": alias, "thinking": ["low", "medium"],
                 "accounts": {"only": {"model": model}}} for alias, model in (("quick", "p/first"), ("safe", "p/second"))]
        table = {"rows": rows}
        self.write_table(table)
        self.write_listing([("p", "first"), ("p", "second"), ("openai-codex", "gpt-6.2-sol")])
        coordinator = self.term("t33", "tb-coord", app="claude-code", status_state="done", role="coordinator",
                                pid=5104, fg_name="claude")
        argv = ["--set", json.dumps({"version": 1, "space": space, "roles": {
            "coordinator": {"model": "codex/sol", "thinking": "medium"},
            "worker": {"model": "table/pi/quick", "thinking": "low"},
            "reviewer": {"model": "table/pi/safe", "thinking": "medium"}}})]
        patch = mock.patch.object(role_set.handoff, "parse_roles", reader)
        with self.subTest(case="no planned handoff"):
            self.write_state({"t33": coordinator})
            code, lines, err = self.run_main(argv + ["--dry-run"], patch)
            dry = lines[0]
            names = self.read_with_table(table, lambda: role_set.spawn.notice_roles(dry["role_models_text"]))
            self.assertEqual((code, dry["start_refusal"], dry["role_models"], dry["handoff_command"],
                              {key: inputs["model"] for key, inputs in names.items()}),
                             (0, None, True, None, {"coordinator": "openai-codex/gpt-6.2-sol", "worker": "quick",
                                                    "reviewer": "safe"}), err)
        with self.subTest(case="a planned handoff"):
            self.write_claude_transcript(5104, "sess-5104", 100001, 100000, 0)
            self.write_state({"t33": coordinator})
            code, lines, err = self.run_main(argv + ["--dry-run"], patch)
            self.assertTrue(lines[0]["handoff"] and "safe" in (lines[0]["start_refusal"] or ""), lines)
            self.write_state({"t33": coordinator})
            code, lines, err = self.run_main(argv, patch)
            self.assertEqual((code, lines[-1]["done"], self.delivered()), (1, 0, []), lines)

    def test_active_changes_only_active_and_returns_the_new_table(self):
        table = self.example_table(active_codex="2")
        path = self.write_table(json.dumps(table) + "\n")
        proc = self.run_raw(["--active", "codex", "1"])
        self.assertEqual((proc.returncode, self.calls()), (0, []), proc.stdout + proc.stderr)
        table["active"]["codex"] = "1"
        with open(path, "rb") as f:
            saved = f.read()
        self.assertEqual(json.loads(saved), table)
        out = json.loads(proc.stdout)
        self.assertEqual(out["table"]["active"], table["active"])
        self.assertIs(out["table"]["set_active"], True)

        self.assert_bad_input(self.run_raw(["--active", "codex", "9"]))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), saved)
        self.assertFalse(os.path.exists(self.pi_log))
        listed = json.loads(self.run_raw(["--models"]).stdout)
        self.assertEqual(out, {"version": 1, "ok": True, "table": listed["table"]})

    @full_edition
    def test_models_gives_the_table_for_each_status_and_keeps_its_answer(self):
        self.write_listing([("github-copilot", "gpt-6-sol")])
        keys = {"version", "status", "error", "active", "rows", "left_out", "labels"}
        table = self.example_table(login=False)
        quick = next(r for r in table["rows"] if r["alias"] == "quick")
        # quick-b: the accounts of quick, so its problem names its own row.
        table["rows"].append(dict(quick, alias="quick-b", accounts={"1": {"model": "openai-codex/gpt-6.2-sol"},
                                                                   "2": dict(quick["accounts"]["2"])}))
        table["rows"].append({"alias": "local x", "harness": "pi", "family": "local",
                              "accounts": {"local": {"model": "local/x"}}, "thinking": ["low"]})
        invalid = '{"rows": [{"alias": "x"}]}'
        for status, written in (("none", None), ("ok", table), ("invalid", invalid)):
            with self.subTest(status=status):
                if written is not None:
                    self.write_table(written)
                proc = self.run_raw(["--models"])
                out = json.loads(proc.stdout)
                got = out.pop("table")
                self.assertEqual((proc.returncode, out), (0, {"version": 1, "ok": True, "providers": {"copilot": {
                    "models": ["copilot/gpt-6-sol"], "thinking": list(role_set.PROVIDER_THINKING["copilot"])}}}))
                self.assertEqual((keys - set(got), got["version"], got["status"]), (set(), 1, status))
                if status != "ok":
                    self.assertEqual((got["active"], got["rows"], got["left_out"], got["labels"]), ({}, [], [], {}))
                    self.assertTrue(got["error"] is None if status == "none" else
                                    0 < len(got["error"]) <= 300 and "\n" not in got["error"])
                    continue
                rows = {r["name"]: r for r in got["rows"]}
                self.assertEqual(([r["name"] for r in got["left_out"]], [r["name"] for r in got["rows"]]),
                                 (["local x"], ["deep", "quick", "gateway-quick", "slug", "agy-opus", "fable-a",
                                               "fable-b", "quick-b"]))
                self.assertEqual({k: rows["quick"][k] for k in ("label", "account", "model", "needs_level")},
                                 {"label": "table/pi/quick", "account": "2", "model": "openai-codex-2/gpt-6.3-astra",
                                  "needs_level": False})
                # The mark login: false of the active account; the problem of each row names that row.
                self.assertTrue("login" in rows["quick"]["problem"] and "quick-b" in rows["quick-b"]["problem"])
                self.assertEqual((rows["slug"]["needs_level"], rows["slug"]["model"], rows["deep"]["problem"]),
                                 (True, "gemini-4-neon-<level>", None))
        with self.subTest(case="a failed listing keeps its answer and adds the table"):
            self.write_table(invalid)
            self.env["FAKE_PI_LISTING"] = os.path.join(self.root, "no-listing")
            proc = self.run_raw(["--models"])
            out = json.loads(proc.stdout)
            self.assertEqual((proc.returncode, out["ok"], out["table"]["status"]), (1, False, "invalid"))

    @full_edition
    def test_each_text_form_reads_back_with_the_launch_of_the_helper(self):
        import handoff
        self.write_table(self.example_table())
        # Each form that the helper writes: a table label, an old label that follows a row (also agy with no level),
        # a fixed label with no row, a level that the row does not list, and a Claude account of a reviewer slot.
        payload = {"version": 1, "space": "sp-empty", "roles": {
            "coordinator": {"model": "table/agy/slug", "thinking": "medium"},
            "worker": {"model": "table/claude/deep", "thinking": "xhigh"},
            "researcher": {"model": "codex/luna", "thinking": "high"},
            "reviewer": {"model": "codex/astra", "thinking": "medium"},
            "reviewer2": {"model": "agy/neon"},
            "reviewer3": {"model": "claude/opus", "thinking": "medium", "account": "3"},
            "reviewer4": {"model": "agy/neon", "thinking": "xhigh"}}}
        saved = role_set.spawn.TABLE
        with mock.patch.dict(os.environ, self.env, clear=True):
            role_set._table = None
            try:
                _, roles = role_set.validate_payload(json.dumps(payload))
                table, _ = role_set.run_table()
                value, line = role_set.handoff_roles_value(roles), role_set.role_models_notice(roles)
                # The agy target of the handoff command carries its level as its own argument (`agy slug medium`):
                # handoff_coordinator passes it as --thinking, and spawn.py builds the slug of the row from it.
                target = role_set.handoff_command("claude", roles["coordinator"], roles).split()[1:4]
                opts = role_set.spawn.apply_table(dict(zip(("harness", "model", "thinking"), target), account=None))
                section = handoff.roles_section(handoff.parse_roles(value))
                back, notice = role_set.spawn.section_roles(section), role_set.spawn.notice_roles(line)
            finally:
                role_set._table, role_set.spawn.TABLE = None, saved
        fields = {part.split(":")[0]: part.split(":") for part in value.split(",")}
        for part in value.split(","):
            self.assertTrue("`" not in part and (len(part.split(":")) == 3 or part.split(":")[3] in
                                                 role_set.model_table.LEVELS), value)

        def final(inputs):
            return role_set.spawn.effective(role_set.model_table.normalize_inputs(table, inputs))

        self.assertEqual((target, opts["model"]), (["agy", "slug", "medium"], "gemini-4-neon-medium"))
        for key, spec in roles.items():
            if key == "coordinator":
                continue
            with self.subTest(key=key):
                choice = spec.get("table")
                if choice is not None:
                    hit = role_set.model_table.lookup(table, choice["name"], harness=choice["harness"],
                                                      thinking=choice["thinking"])
                    want = role_set.spawn.effective(dict(hit, account=hit["claude_account"]))
                    # A choice of a row whose name reads back names the row: the account follows `active`.
                    self.assertEqual(fields[key][2], choice["name"])
                else:
                    harness, model, thinking = role_set.map_label(spec["model"], spec.get("thinking"))
                    want = role_set.spawn.effective({"harness": harness, "account": spec.get("account"),
                                                     "model": model, "thinking": thinking})
                self.assertEqual((final(back[key]), final(notice[key])), (want, want), (value, section))

    # A Start compares what the owner chose: the row of the model table, and whether the account is fixed or follows
    # the active account of the row. With the example table (active Claude account 2), both choices
    # give the same launch today: claude2, claude-opus-5-6, medium.
    FIXED = {"reviewer": {"model": "claude/opus", "thinking": "medium", "account": "2"}}
    FOLLOWS = {"reviewer": {"model": "table/claude/deep", "thinking": "medium"}}

    @contextlib.contextmanager
    def in_process(self):
        """role_set in this process with the environment of the test: its model table, its notice record, a new
        snapshot of the table for the run."""
        saved = role_set.spawn.TABLE
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(role_set._common, "STATE_DIR", self.state_dir):
            role_set._table = None
            try:
                yield
            finally:
                role_set._table, role_set.spawn.TABLE = None, saved

    def payload_roles(self, roles):
        return role_set.validate_payload(json.dumps({"version": 1, "space": "sp-demo", "roles": roles}))[1]

    def second_start(self, first, paste):
        """The role models notice that a second Start of `first` plans, after a first Start of `first` (its notice
        recorded with no outcome) and a paste into the coordinator: the Copy text of the payload roles `paste`, or a text
        `paste` with the inputs as the owner wrote them (`worker: --harness pi --model ...`). {"already_sent": outcome}: the
        second Start sends nothing."""
        pid, start = os.getpid(), 1_900_000_000
        transcript = os.path.join(self.root, "coordinator.jsonl")
        plan = {"coordinator": {"address": "t33"}, "do_handoff": False, "coord_transcript": transcript,
                "coord_identity": {"harness": "claude", "cpid": pid, "tpid": pid}}

        def said(text, at):
            return {"type": "user", "promptSource": "typed", "message": {"role": "user", "content": text},
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))}
        self.write_table(self.example_table())
        with self.in_process():
            first = self.payload_roles(first)
            prefix = role_set.COPY_NOTICE_PREFIX
            pasted = (f"{prefix} The owner chose these role models: {paste}." if isinstance(paste, str)
                      else role_set.role_models_notice(self.payload_roles(paste), prefix=prefix))
            with mock.patch.object(role_set.time, "time", return_value=start):
                notice = role_set.plan_notice(plan, first)
                role_set.write_notice_record("t33", notice["value"], pid, pid)
            with open(transcript, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(e) + "\n" for e in (said(notice["text"], start), said(pasted, start + 60)))
            with mock.patch.object(role_set.time, "time", return_value=start + 120):
                return role_set.plan_notice(plan, first)

    def assert_the_notice_restores(self, first, paste):
        """The second Start of `first` after the paste of `paste` plans the notice of `first` again."""
        notice = self.second_start(first, paste)
        with self.in_process():
            want = role_set.notice_value(self.payload_roles(first))
        self.assertEqual((notice or {}).get("value"), want, notice)

    @full_edition
    def test_a_start_after_a_paste_of_the_other_kind_of_choice_sends_its_notice_again(self):
        # The paste has the same launch today and is the newest source: only the notice of the Start puts the fixed
        # account (or the name that follows the active account) in force again. The same rule in both directions.
        # The Pi row quick has two accounts (active Codex account 2): its name follows, its exact ID is fixed.
        for case, first, paste in (
                ("a fixed account, then a pasted table name", self.FIXED, self.FOLLOWS),
                ("a table name, then a pasted fixed account", self.FOLLOWS, self.FIXED),
                ("a Pi table name, then a pasted exact provider ID", {"worker": {"model": "table/pi/quick",
                                                                                 "thinking": "high"}},
                 "worker: --harness pi --model openai-codex-2/gpt-6.3-astra --thinking high")):
            with self.subTest(case=case):
                self.assert_the_notice_restores(first, paste)

    @full_edition
    def test_a_start_after_a_paste_of_another_row_with_the_same_launch_sends_its_notice_again(self):
        # fable-a and fable-b have one account each and the same launch: the paste of the other row is another
        # choice, and the row decides the checks of spawn.py (the login, the quota).
        self.assert_the_notice_restores({"worker": {"model": "table/claude/fable-a", "thinking": "medium"}},
                                        {"worker": {"model": "table/claude/fable-b", "thinking": "medium"}})

    @full_edition
    def test_a_start_that_repeats_the_newest_choice_sends_nothing(self):
        for case, choice in (("a fixed account", self.FIXED), ("a table name", self.FOLLOWS)):
            with self.subTest(case=case):
                # The record of second_start has no outcome, as an entry of an earlier version.
                self.assertEqual(self.second_start(choice, choice).get("already_sent"), "unknown")

    @full_edition
    def test_a_planned_handoff_keeps_a_fixed_account_fixed_and_a_table_name_following(self):
        import handoff
        table = self.example_table()
        self.write_table(table)
        plan = {"launch": [], "do_handoff": True}
        with self.in_process():
            roles = self.payload_roles(dict(self.FIXED, worker=self.FOLLOWS["reviewer"],
                                            coordinator={"model": "codex/sol", "thinking": "medium"}))
            self.assertIsNone(role_set.start_refusal(plan, roles))
            parsed = handoff.parse_roles(role_set.handoff_roles_value(roles))
            # A section of the handoff file that writes the active account into the line of the name reads the same
            # launch today, as a fixed account: the Start refuses.
            section = handoff.roles_section
            with mock.patch.object(handoff, "roles_section", lambda rows: section(
                    [(*row[:4], row[4] or "2") for row in rows])):
                self.assertIsNotNone(role_set.start_refusal(plan, roles))
        # After the handoff the owner makes Claude account 1 active: the name follows it, the fixed account stays.
        table["active"]["claude"] = "1"
        section = self.read_with_table(table, lambda: role_set.spawn.section_roles(handoff.roles_section(parsed)))
        for role, account, want in (("worker", None, (0, ("claude", "1", "claude-opus-5-6", "medium"))),
                                    ("reviewer", "2", (0, ("claude", "2", "claude-opus-5-6", "medium"))),
                                    ("reviewer", "1", (role_set.spawn.EXIT["role_models"], None))):
            with self.subTest(role=role, account=account):
                code, err, launch = self.spawn_decision(table, section, role, account)
                self.assertEqual((code, launch), want, err)


if __name__ == "__main__":
    unittest.main()

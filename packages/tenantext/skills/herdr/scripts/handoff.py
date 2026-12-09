#!/usr/bin/env python3
"""Hand the work of this coordinator pane to a new coordinator, then close this pane.

Usage: handoff.py --file <handoff.md> [--harness claude|pi|agy] [--account 1|2] [--model NAME] [--thinking LEVEL]
                  [--timeout SECONDS] [--roles ROLE:HARNESS:MODEL[:THINKING],...] [--job-wait SECONDS]
                  [--job-limit SECONDS]
       handoff.py --check-caller

1. Checks: inside Herdr, this pane is a coordinator (a record of init.py or spawn.py), and the
   handoff file exists and is not empty. A bad --roles or --account value fails first. A failed check starts
   nothing. --account applies only when the harness of the new coordinator is claude.
2. Appends the open task panes of the workspace to the handoff file. A rerun replaces that section.
   With --roles (the Role models choices of the owner, from role_set.py) it also writes the section
   "## Role models of the owner": the spawn.py inputs of each role. The harness field claude1 or claude2 gives
   `--harness claude --account 1` or `2` there. The roles reviewer2 to reviewer4 are the reviewer slots 2 to 4
   (the reviewer is slot 1); the section carries them, and the new coordinator gets them in force. Without --roles
   it removes that section. While the free review of this coordinator is on (free_review.py), it writes the section
   "## Free review" with `State: on.`; spawn.py puts that state into the record of the new coordinator. Else it
   removes that section, so a copied handoff file cannot turn the free review on.
3. Starts the new coordinator with spawn.py --role coordinator (model and thinking: the request,
   else models.json, as spawn.py resolves them). The harness defaults to the harness of this pane.
   --account 1 or 2 goes to spawn.py, which starts the program claude1 or claude2 in place of claude.
   The new coordinator starts in the start folder of this pane, not in the last `cd` of its shell tool
   (start_folder).
4. The new pane reads the handoff but waits for a separate work prompt. Before the accepted reply is
   recorded, a failure rolls back only this invocation's new coordinator. A failed rollback needs owner review.
5. Recording acceptance transfers ownership. Send work once. Close only after delivery or a recorded delivery failure.
   On uncertainty the successor inspects both panes; the old coordinator never resumes work.

Linux file-output jobs can continue with a stopped terminal-root agent. A child of this handoff waits for a delivery
result on its private input pipe. Only then may it close the verified retired terminal at job end or the time limit.
Capture-dependent jobs use the bounded wait before spawn. With no job the running agent can run its exit hooks.

Exit codes: see the `handoff` entry of contract.json.
"""
import datetime
import fcntl
import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _common import (CONTRACT, RETIRED_ROLE, ROLES, TASK_ROLES as PANE_TASK_ROLES, agent_info, ask_reply, clip, core_error_kind,  # noqa: E402
                     core_get, core_harness, core_record, core_role, core_role_tab, core_screen, core_terminals, error_code,
                     exit_codes, hc, herdr, herdr_app_pane, is_retired, live_agents, move_coordinator_links,
                     parent_pid, read_record, record_path, remove_record, require_backend, tabs, write_record)
import free_review  # noqa: E402

EXIT = exit_codes("handoff")
SPAWN_EXIT = exit_codes("spawn")
MARKER = CONTRACT["handoff"]["accepted_marker"]
ASK_EXIT = exit_codes("ask")
# On ask.py exit 4, the first word of its line before the screen: the prompt was not sent, or it was sent and the
# target then stopped on a question or an approval.
NOT_SENT_PREFIX = CONTRACT["ask"]["not_sent_line_prefix"]
BLOCKED_PREFIX = CONTRACT["ask"]["blocked_line_prefix"]
REPLY_LINE = "--- reply ---\n"
HARNESSES = ("claude", "pi", "agy")
# The values of --account: the values of spawn.py --account (claude1 or claude2 in place of claude).
ACCOUNTS = ("1", "2")
# The second prompt only has to start a turn: ask.py waits this long, then exit 124 means the turn still works.
SEND_SECONDS = 45
# ask.py ends by itself at --timeout; this extra time only guards against a hung ask.py.
ASK_GRACE = 300
SECTION = "## Open panes at the handoff"
FENCE = re.compile(r"( {0,3})(`{3,}|~{3,})(.*)")  # a Markdown code fence line (CommonMark)
LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")  # a Markdown line: only LF, CR and CRLF end it
from role_models_text import EXTRA_SLOTS, ROLES_SECTION  # noqa: E402  (shared with spawn.py)
ROLES_HARNESSES = ("pi", "claude", "agy")
# The harness field of --roles for an account slot of claude: claude1 or claude2 (as the owner says it).
ROLES_ACCOUNTS = {f"claude{n}": n for n in ACCOUNTS}
# The task roles of --roles, and the reviewer slots 2 to 4 (reviewer2 to reviewer4; slot 1 is the reviewer).
TASK_ROLES = ("researcher", "scout", "worker", "reviewer", *EXTRA_SLOTS)
TASK_NAME = re.compile(r"-(%s)-[0-9]+\Z" % "|".join(PANE_TASK_ROLES))
# After `hc kill` of the own terminal the helper waits this long for the state "finished", then gives up.
REMOVE_SECONDS = 60
ROLLBACK_SECONDS, ROLLBACK_POLL = 10, 0.2
JOBS_SECTION = "## Long commands at the handoff"
QUESTION_SECTION = "## Open question of the previous coordinator"
# The defaults of --job-wait (the wait gate) and --job-limit (the watchdog), in seconds.
JOB_WAIT = 600
JOB_LIMIT = 86400
# The watchdog checks the commands this often; after a failed close it tries again this often and this many times.
JOB_POLL = 5
CLOSE_TRIES, CLOSE_PAUSE = 5, 30
WATCHDOG_READY_SECONDS = 30  # includes a core_get call (20 seconds)
# A handoff waits this long for the lock of the journal handoffs.jsonl, then records a failure.
JOURNAL_WAIT, JOURNAL_POLL = 5, 0.05
MAX_STANDBY = 86400
WATCHDOG_FLAG = "--watchdog"
SCRIPTS = frozenset(n for n in os.listdir(HERE) if n.endswith((".py", ".sh")))


def fail(msg, code):
    print(f"handoff failed: {msg}", flush=True)
    sys.exit(code)


def parse(argv):
    opts = {"file": None, "harness": None, "account": None, "model": None, "thinking": None, "timeout": "900",
            "roles": None, "job_wait": str(JOB_WAIT), "job_limit": str(JOB_LIMIT)}
    i = 0
    while i < len(argv):
        key = argv[i][2:].replace("-", "_") if argv[i].startswith("--") else None
        if key not in opts or i + 1 >= len(argv):
            fail(f"bad argument '{argv[i]}'. {__doc__.splitlines()[2].strip()}", EXIT["usage"])
        opts[key] = argv[i + 1]
        i += 2
    if opts["roles"] is not None:
        opts["role_models"] = parse_roles(opts["roles"])
    if not opts["file"]:
        fail("--file is required", EXIT["usage"])
    if opts["harness"] and opts["harness"] not in HARNESSES:
        fail(f"--harness must be one of {', '.join(HARNESSES)}", EXIT["usage"])
    if opts["account"] is not None:
        if opts["account"] not in ACCOUNTS:
            fail(f"--account must be one of {', '.join(ACCOUNTS)}", EXIT["usage"])
        if opts["harness"] and opts["harness"] != "claude":
            fail(f"--account applies only to --harness claude, not to --harness {opts['harness']}", EXIT["usage"])
    for key in ("timeout", "job_wait", "job_limit"):
        try:
            opts[key] = int(opts[key])
        except ValueError:
            opts[key] = 0
        if opts[key] <= 0:
            fail(f"--{key.replace('_', '-')} must be a positive number of seconds", EXIT["usage"])
    return opts


def parse_roles(value):
    """Parse `<role>:<harness>:<model>[:<thinking>],...` into [(role, harness, model, thinking or None, account
    or None)].

    The harness field claude1 or claude2 gives the harness claude and the account 1 or 2. A bad form, an unknown
    role, a role two times, an empty field, an unknown harness or an account on another harness exits with usage."""
    out = []
    for part in value.split(","):
        fields = part.split(":")
        if len(fields) not in (3, 4) or not all(f and f == f.strip() for f in fields):
            fail(f"bad --roles part {part!r}: give role:harness:model[:thinking]", EXIT["usage"])
        role, harness, model = fields[:3]
        if role not in TASK_ROLES:
            fail(f"bad --roles part {part!r}: the role must be one of {', '.join(TASK_ROLES)}", EXIT["usage"])
        if any(r[0] == role for r in out):
            fail(f"bad --roles value: the role {role} is there two times", EXIT["usage"])
        account = ROLES_ACCOUNTS.get(harness)
        if account:
            harness = "claude"
        elif harness not in ROLES_HARNESSES:
            fail(f"bad --roles part {part!r}: the harness must be one of "
                 f"{', '.join(ROLES_HARNESSES + tuple(ROLES_ACCOUNTS))}; an account applies only to claude",
                 EXIT["usage"])
        out.append((role, harness, model, fields[3] if len(fields) == 4 else None, account))
    return out


def check_caller():
    """Return (pane id, workspace id, harness) of the calling coordinator pane. Exit with usage otherwise."""
    if os.environ.get("HERDR_ENV") != "1":
        fail("not inside a Herdr pane (HERDR_ENV is not 1)", EXIT["usage"])
    me = os.environ.get("HERDR_PANE_ID")
    record = read_record(me) if me else None
    if not record or record.get("pane_id") != me or record.get("role") != "coordinator":
        fail(f"pane {me} is not a coordinator: no coordinator record of init.py or spawn.py. Run init.py first.",
             EXIT["usage"])
    info = agent_info(me) or {}
    harness = info.get("agent") or record.get("harness")
    harness = "pi" if harness == "pi-bolt" else harness
    return me, record.get("workspace_id"), harness


def check_core_caller(found):
    """Return (address, space, harness) of the calling coordinator on herdr-core. Exit with usage otherwise.

    The caller is a local pane of the Herdr app (herdr_app_pane) whose valid record (core_record) has the role
    coordinator and the space of the pane.
    """
    me = herdr_app_pane(found)
    address = (me or {}).get("address") or found.get("terminal")
    record = core_record(dict(me, address=address)) if me else None
    space = ((me or {}).get("labels") or {}).get("herdr.space")
    if (not record or record.get("role") != "coordinator" or record.get("workspace_id") != space
            or is_retired(me)):
        fail(f"terminal {address} is not a coordinator pane of the Herdr app: no valid coordinator record of "
             "init.py or spawn.py. Run init.py first.", EXIT["usage"])
    if (me.get("labels") or {}).get("skill.role") != "coordinator":
        fail(f"terminal {address} needs the explicit label skill.role=coordinator before handoff", EXIT["usage"])
    harness = core_harness(me) or record.get("harness")
    harness = "pi" if harness == "pi-bolt" else harness
    return address, space, harness


def _refuse_task_role(pane, role):
    print(f"role={role} pane={pane} status=refused: this pane is a {role} pane", flush=True)
    sys.exit(EXIT["task_role"])


def check_caller_only():
    """Read-only check of the calling pane's role on either backend. Starts and writes nothing."""
    found = require_backend("handoff", core=True)
    if found["backend"] == "core":
        me = herdr_app_pane(found)
        if not me:
            fail(f"terminal {found.get('terminal')} is not a pane of the Herdr app "
                 "(no herdr.space or herdr.tab label)", EXIT["usage"])
        address = me.get("address") or found.get("terminal")
        labels = me.get("labels") or {}
        space = labels.get("herdr.space")
        record = core_record(dict(me, address=address))
        record_role = record.get("role") if record else None
        label_role = labels.get("skill.role")
        for role in (record_role, label_role):
            if role in PANE_TASK_ROLES:
                _refuse_task_role(address, role)
        if is_retired(me):
            print(f"role={RETIRED_ROLE} pane={address} status=refused: retired coordinator", flush=True)
            sys.exit(EXIT["usage"])
        if record and record_role == "coordinator" and record.get("workspace_id") == space:
            if label_role != "coordinator":
                print(f"role=coordinator pane={address} status=missing-label: "
                      "needs the explicit label skill.role=coordinator before handoff", flush=True)
                sys.exit(EXIT["usage"])
            print(f"role=coordinator pane={address} status=ok", flush=True)
            return
        if label_role != "coordinator":
            match = TASK_NAME.search(me.get("name")) if isinstance(me.get("name"), str) else None
            if match:
                _refuse_task_role(address, match.group(1))
            if space:
                for role in PANE_TASK_ROLES:
                    if labels.get("herdr.tab") == core_role_tab(labels, role):
                        _refuse_task_role(address, role)
        print(f"role=none pane={address} status=needs-init: no coordinator record yet; run init.py first", flush=True)
        sys.exit(EXIT["usage"])

    if os.environ.get("HERDR_ENV") != "1":
        fail("not inside a Herdr pane (HERDR_ENV is not 1)", EXIT["usage"])
    me = os.environ.get("HERDR_PANE_ID")
    if not me:
        fail("not inside a Herdr pane (HERDR_PANE_ID is not set)", EXIT["usage"])
    record = read_record(me)
    valid = record if (record and record.get("pane_id") == me) else None
    role = valid.get("role") if valid else None
    if role in PANE_TASK_ROLES:
        _refuse_task_role(me, role)
    if role == "coordinator":
        print(f"role=coordinator pane={me} status=ok", flush=True)
        return
    if shutil.which("herdr"):
        code, data, _ = herdr("pane", "get", me, timeout=15)
        pane = ((data or {}).get("result") or {}).get("pane") or {}
        if code == 0 and pane.get("tab_id") and pane.get("workspace_id"):
            my_tab = next((t for t in tabs(pane["workspace_id"]) if t.get("tab_id") == pane["tab_id"]), {})
            if my_tab.get("label") in PANE_TASK_ROLES:
                _refuse_task_role(me, my_tab["label"])
    print(f"role=none pane={me} status=needs-init: no coordinator record yet; run init.py first", flush=True)
    sys.exit(EXIT["usage"])


def check_file(path):
    path = os.path.realpath(path)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as exc:
        fail(f"cannot read the handoff file {path}: {exc.strerror}", EXIT["usage"])
    if not text.strip():
        fail(f"the handoff file {path} is empty", EXIT["usage"])
    return path, text


def open_panes(workspace_id, me):
    """One line for each open pane of the workspace that hosts an agent and is no coordinator.

    The source is the one of panes.py: `herdr pane list` and the names of `herdr agent list`.
    """
    code, data, raw = herdr("pane", "list", "--workspace", workspace_id)
    if code != 0 or not data or error_code(data):
        fail(f"pane list failed: {raw[:200]}", EXIT["usage"])
    names = {a["pane_id"]: a.get("name") or "-" for a in live_agents()}
    tab_labels = {t["tab_id"]: t.get("label") for t in tabs(workspace_id)}
    lines = []
    for p in data["result"]["panes"]:
        pid = p["pane_id"]
        record = read_record(pid) or {}
        role = record.get("role") or (tab_labels.get(p.get("tab_id")) if tab_labels.get(p.get("tab_id")) in ROLES else None)
        refuse_pending(me, pid, role, record)
        if pid == me or role == "coordinator" or not (p.get("agent") or record):
            continue
        lines.append(f"- `{pid}` {names.get(pid, '-')}, role {role or '-'}, status {p.get('agent_status') or '-'}, "
                     f"cwd `{p.get('cwd') or '-'}`")
    return lines


def core_open_panes(space, me):
    """On herdr-core: one line for each live local terminal of the space that is not `me`, no coordinator, and
    hosts an agent or has a valid record. The source is the one of panes.py: core_terminals(space). A retired old
    coordinator (label skill.role RETIRED_ROLE) is out: it is stopped or closing and never replies.
    """
    terminals = core_terminals(space)
    if terminals is None:
        fail("could not list the herdr-core terminals of the space", EXIT["usage"])
    lines = []
    for t in terminals:
        address = t.get("address")
        role = core_role(t)
        refuse_pending(me, address, role, core_record(t))
        if (address == me or role == "coordinator" or is_retired(t)
                or not ((t.get("status") or {}).get("app") or core_record(t))):
            continue
        lines.append(f"- `{address}` {t.get('name') or '-'}, role {role or '-'}, "
                     f"status {(t.get('status') or {}).get('state') or '-'}, cwd `{t.get('cwd') or '-'}`")
    return lines


def refuse_pending(me, pane, role, record):
    if pane != me and role == "coordinator" and (record or {}).get("owner_pane_id") == me:
        fail(f"previous candidate {pane} is still present. Inspect its handoff record before another launch.",
             EXIT["usage"])


def cut_section(text, heading=SECTION):
    """The text without an earlier section `heading` outside a fence, up to the next `# ` or `## ` heading outside a
    fence. The fence state counts from the first line, so a heading line inside a fenced block starts no cut."""
    lines = LINE.findall(text)
    start, end, fence = None, len(lines), None  # fence: the character and length of the open fence
    for i, line in enumerate(lines):
        # A CommonMark fence: up to three spaces, then three or more backticks or tildes. A closing fence uses the
        # same character, at least as many, and only spaces or tabs after it.
        run = FENCE.match(line)
        if fence is None and run and not (run[2][0] == "`" and "`" in run[3]):
            fence = (run[2][0], len(run[2]))
            continue
        if fence is not None:
            if run and run[2][0] == fence[0] and len(run[2]) >= fence[1] and not run[3].rstrip("\r").strip(" \t"):
                fence = None
            continue
        if start is None:
            if line.rstrip() == heading:
                start = i
        elif line.startswith(("# ", "## ")):
            end = i
            break
    if start is None:
        return text
    return "".join(lines[:start] + lines[end:])


def roles_section(role_models):
    """The section ROLES_SECTION for the parsed --roles value, or "" without one."""
    if not role_models:
        return ""
    lines = []
    for role, harness, model, thinking, account in role_models:
        inputs = (f"--harness {harness}" + (f" --account {account}" if account else "") + f" --model {model}"
                  + (f" --thinking {thinking}" if thinking else ""))
        lines.append(f"- {role}: `{inputs}`")
    roles = {r[0] for r in role_models}
    if "researcher" in roles and "scout" not in roles:
        lines.append("- scout: the researcher choice also applies to the scout.")
    if roles & set(EXTRA_SLOTS):
        lines.append("- reviewer slots: the reviewer is slot 1, the main reviewer with the merge gate; reviewer2 to "
                     "reviewer4 are the filled reviewer slots 2 to 4, the members of a council.")
    body = "\n".join(lines)
    return (f"\n{ROLES_SECTION}\n\nThe owner chose these in the window \"Role models\" at this handoff.\n\n"
            f"{body}\n\nStart each pane of these roles with these inputs. They come before the local models file "
            "and before your memory of earlier defaults. A later word of the owner for one task or one role comes "
            "before them. A role with no line here uses the request or the local models file.\n")


def append_panes(path, text, lines, role_models=None, jobs="", free=False):
    """Write the sections of the role models, the free review (`free`: its state is on), the open panes and the long
    commands (`jobs`, the text of jobs_section) at the end of the handoff file. Earlier copies of these sections go
    first, so a copied free review section cannot turn it on."""
    body = "\n".join(lines) if lines else "- none"
    section = (f"\n{SECTION}\n\n{body}\n\nCollect their replies with `ask.py <pane-id> --wait-only` or "
               "`last-reply.py <pane-id>`; do not send them a second task.\n")
    # An older roles section goes in each case (a handoff file can be a copy of an earlier one).
    kept = text
    for heading in (SECTION, ROLES_SECTION, free_review.SECTION, JOBS_SECTION, QUESTION_SECTION):
        kept = cut_section(kept, heading)
    kept = kept.rstrip("\n") + "\n"
    try:
        write_file(path, kept + roles_section(role_models) + free_review.section(free) + section + jobs)
    except OSError as exc:
        fail(f"cannot append the open panes to {path}: {exc.strerror}", EXIT["usage"])


def write_file(path, text):
    """Replace the text of the handoff file in one step. A symlinked handoff file stays a link; its target gets
    the text."""
    path = os.path.realpath(path)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".handoff-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        os.replace(tmp, path)
    except OSError:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def spawned_terminal(record):
    """True when spawn.py started the herdr-core terminal: its argv has the form of app_command in spawn.py.

    Not the `cwd` of the skill record: role_set.py --coordinator can write that record again without it. A record
    with no argv counts as spawned, so start_folder keeps its `cwd`.
    """
    argv = record.get("argv")
    return not isinstance(argv, list) or not argv or argv[1:3] == ["-ic", 'exec "$@"']


def agent_folder(root, pid=None):
    """The working folder of the agent process: the nearest ancestor of `pid` (default: this process), up to the
    terminal process `root`, whose program is a harness. None when there is none, or without /proc (macOS)."""
    pid = os.getpid() if pid is None else pid
    seen = set()
    while isinstance(pid, int) and pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
                name = f.read().strip()
            if name in HARNESSES:
                folder = os.readlink(f"/proc/{pid}/cwd")
                return folder if os.path.isdir(folder) else None  # a deleted folder starts nothing
        except OSError:
            return None  # no /proc (macOS), or the process is not readable: the caller keeps the folder of `hc get`
        if pid == root:
            return None
        pid = parent_pid(pid)
    return None


# ---------------------------------------------------------------------------
# Long commands of the own agent (Linux /proc). The probes per harness are in SPAWN.md, "Coordinator handoff".
# ---------------------------------------------------------------------------
def read_stat(pid):
    with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
        fields = f.read().rsplit(")", 1)[1].split()
    return fields[0], int(fields[1]), int(fields[2]), int(fields[3]), int(fields[19])


def proc_stat(pid):
    try:
        return read_stat(pid)
    except (OSError, ValueError, IndexError):
        return None


def proc_argv(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def fd_target(pid, fd):
    try:
        return os.readlink(f"/proc/{pid}/fd/{fd}")
    except OSError:
        return None


def agent_process(root, pid=None):
    """(pid, start ticks) of the agent process: the ancestor of `pid` (default: this process) nearest to the terminal
    process `root`, at or below it, whose program is a harness. The topmost one, so a helper of the harness with the
    same name (a task under agy) is not taken for it. None when `root` is no ancestor (also in a PID namespace of
    its own, such as the sandbox of an agy task, which does not see `root`), or without /proc."""
    pid = os.getpid() if pid is None else pid
    found, seen = None, set()
    while isinstance(pid, int) and pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
                if f.read().strip() in HARNESSES:
                    found = pid
        except OSError:
            return None
        if pid == root:
            st = proc_stat(found) if found else None
            return (found, st[4]) if st else None
        pid = parent_pid(pid)
    return None


def absent_pid(pid):
    """Signal zero checks existence without sending a signal. A hidden PID is not a confirmed exit."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def alive(pid, start):
    """True for a live match, False for confirmed exit or PID reuse, None for unreadable state."""
    try:
        st = read_stat(pid)
    except (FileNotFoundError, ProcessLookupError):
        return False if absent_pid(pid) else None
    except (OSError, ValueError, IndexError):
        return None
    return st[4] == start and st[0] not in ("Z", "X")


def remaining_jobs(jobs):
    return [j for j in jobs if alive(j["pid"], j["start"]) is not False]


def runs_skill_script(pid):
    """True when an argument of the process names a script of this folder (ask.py, watch.py, handoff.py, ...)."""
    for arg in proc_argv(pid):
        if os.path.basename(arg) in SCRIPTS:
            if not os.path.isabs(arg):
                try:
                    arg = os.path.join(os.readlink(f"/proc/{pid}/cwd"), arg)
                except OSError:
                    continue
            if os.path.realpath(os.path.dirname(arg)) == os.path.realpath(HERE):
                return True
    return False


def proc_comm(pid):
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def proc_exe(pid):
    try:
        return os.path.realpath(f"/proc/{pid}/exe")
    except OSError:
        return None


def _valid_pid(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def _valid_created_ms(created_ms):
    return isinstance(created_ms, (int, float)) and not isinstance(created_ms, bool) and created_ms > 0


def _valid_agent(agent):
    return (isinstance(agent, (tuple, list)) and len(agent) == 2
            and _valid_pid(agent[0]) and isinstance(agent[1], int) and not isinstance(agent[1], bool) and agent[1] >= 0)


def can_stop_agent(agent, root_pid):
    """True only when `agent` is the terminal's own root process (no interactive shell in between)."""
    return _valid_agent(agent) and _valid_pid(root_pid) and agent[0] == root_pid


def verify_old_terminal(term, address, space, pid, created_ms, allowed_roles=(RETIRED_ROLE, "coordinator")):
    """True only when `term` matches the handoff's terminal address, space, PID, creation time and role."""
    if (not isinstance(term, dict) or not isinstance(address, str) or not address
            or not isinstance(space, str) or not space
            or not _valid_pid(pid) or not _valid_created_ms(created_ms)):
        return False
    labels = term.get("labels") or {}
    return (term.get("address") == address
            and term.get("pid") == pid
            and term.get("created_ms") == created_ms
            and labels.get("herdr.space") == space
            and labels.get("skill.role") in allowed_roles)


def output_plan(agent, pid):
    """Only existing regular-file outputs and /dev/null need no reader in the agent."""
    if not _valid_agent(agent) or not alive(*agent) or fd_target(pid, 0) != "/dev/null":
        return "gate"
    for fd in (1, 2):
        target = fd_target(pid, fd)
        if not target or not os.path.isabs(target):
            return "gate"
        try:
            st = os.stat(f"/proc/{pid}/fd/{fd}")
            if not os.path.samestat(st, os.stat(target)) or not (stat.S_ISREG(st.st_mode) or target == "/dev/null"):
                return "gate"
        except OSError:
            return "gate"
    return "free"


def program_name(pid):
    """The base name of the executable of `pid`, safe for one Markdown line, or "-" when /proc/<pid>/exe is not
    readable. Not the kernel name: a process sets that label itself, and it can hold argument text."""
    try:
        name = os.path.basename(os.readlink(f"/proc/{pid}/exe")).removesuffix(" (deleted)")
    except OSError:
        return "-"
    return "".join("_" if ch == "`" or not ch.isprintable() else ch for ch in name) or "-"


def shown_command(pid, table):
    """The program of `pid` for the handoff file and the messages: the executable base name, no argument, because an
    argument can hold a secret. A `sh -c` wrapper with one child shows that child and the PID of the child."""
    job = pid
    for _ in range(4):
        argv = proc_argv(pid)
        kids = [p for p, st in table.items() if st[1] == pid]
        if len(argv) < 2 or argv[1] != "-c" or len(kids) != 1:
            break
        pid = kids[0]
    name = program_name(pid)
    return name if pid == job else f"{name}, PID {pid}"


def started_at(ticks):
    """The UTC start time of a process from its start ticks, or "-"."""
    try:
        with open("/proc/stat", encoding="utf-8") as f:
            boot = next(int(line.split()[1]) for line in f if line.startswith("btime "))
        when = boot + ticks / os.sysconf("SC_CLK_TCK")
        return datetime.datetime.fromtimestamp(when, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OSError, ValueError, StopIteration):
        return "-"


def long_commands(agent, me=None):
    """Return detached jobs in the visible tree, or raise if the Linux scan cannot establish coverage."""
    if not _valid_agent(agent):
        raise ValueError("cannot verify the agent under the terminal root")
    me = os.getpid() if me is None else me
    table = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                table[int(name)] = read_stat(name)
            except (FileNotFoundError, ProcessLookupError):
                if not absent_pid(name):
                    raise  # A hidden PID may have detached children.
    if agent[0] not in table or table[agent[0]][4] != agent[1]:
        raise ValueError("terminal agent missing or changed during scan")
    kids = {}
    for pid, st in table.items():
        kids.setdefault(st[1], []).append(pid)

    def tree(root):
        out, todo = [], [root]
        while todo:
            pid = todo.pop()
            out.append(pid)
            todo.extend(kids.get(pid, []))
        return out

    sid = table[agent[0]][3]
    agent_exe = proc_exe(agent[0])
    candidates = []
    todo = list(kids.get(agent[0], []))
    while todo:
        pid = todo.pop()
        state, _, _, own, _ = table[pid]
        if state in ("Z", "X"):
            continue
        if own == sid:
            # Preserve the existing pipe-input helper rule. A socket alone proves no helper identity,
            # preserving the harness's own `exe` sandbox helper.
            stdin = fd_target(pid, 0)
            if stdin and stdin.startswith("pipe:"):
                if not (proc_comm(pid) == "exe" and agent_exe and proc_exe(pid) == agent_exe):
                    continue
            todo.extend(kids.get(pid, []))
            continue
        candidates.append(pid)

    jobs = []
    for pid in candidates:
        state, _, _, _, start = table[pid]
        if state in ("Z", "X"):
            continue
        sub = tree(pid)
        if me in sub or any(runs_skill_script(p) for p in sub):
            continue
        plan = output_plan(agent, pid)
        jobs.append({"pid": pid, "start": start, "started": started_at(start), "command": shown_command(pid, table),
                     "out": [fd_target(pid, n) or "-" for n in (1, 2)], "plan": plan})
    return jobs


def scan_jobs(agent):
    if not sys.platform.startswith("linux"):
        return "unsupported", [], f"Linux /proc job protection is unavailable on {sys.platform}"
    try:
        jobs = long_commands(agent)
    except (OSError, ValueError, IndexError) as exc:
        return "unknown", [], str(exc)
    return ("jobs_found" if jobs else "no_jobs"), jobs, ""


def wait_gate(jobs, seconds, pause=JOB_POLL):
    """Wait until each command of `jobs` ends. Exit with jobs_running and the list when `seconds` pass first."""
    print(f"handoff waits up to {seconds} s for {len(jobs)} long command(s) of this pane whose output the pane "
          "holds (wait gate): " + "; ".join(f"PID {j['pid']} `{j['command']}`" for j in jobs), flush=True)
    end = time.monotonic() + seconds
    while True:
        running = remaining_jobs(jobs)
        if not running:
            return
        remaining = end - time.monotonic()
        if remaining <= 0:
            fail("these long commands of this pane still run, and they end with the pane: "
                 + "; ".join(f"PID {j['pid']} started {j['started']} `{j['command']}`" for j in running)
                 + ". Nothing was started. Wait for them or stop them on purpose, then run the handoff again; or start "
                 "such a command in a worker pane.", EXIT["jobs_running"])
        time.sleep(min(pause, remaining))


def jobs_section(path, me, jobs, limit):
    """The section JOBS_SECTION for the kept commands, or "" without one."""
    if not jobs:
        return ""
    lines = []
    for j in jobs:
        log = ", ".join(dict.fromkeys(j["out"]))
        lines.append(f"- PID {j['pid']}, started {j['started']}, `{j['command']}`, log `{log}`")
    return (f"\n{JOBS_SECTION}\n\nThese commands ran in {me} at the last check. After confirmed retirement and "
            f"a delivery result, the watchdog requests closure at job end or after {limit} s. A command still running "
            "then can end with the pane. Inspect the existing outputs before starting any work again. "
            "Start each new long command in a worker pane.\n\n"
            + "\n".join(lines) + "\n")


def refresh_handoff_jobs(path, me, jobs, limit):
    """Refresh or remove JOBS_SECTION in `path` before sending the work prompt, preserving any QUESTION_SECTION."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    updated = cut_section(text, JOBS_SECTION).rstrip("\n") + "\n" + jobs_section(path, me, jobs, limit)
    if updated != text:
        write_file(path, updated)


def freeze(agent):
    """SIGSTOP to the verified terminal-root agent process (pid, start ticks). True only after a verified stop.

    Nothing in this skill sends SIGCONT to it."""
    if not _valid_agent(agent):
        return False
    try:
        pidfd = os.pidfd_open(agent[0])
    except (AttributeError, OSError):
        return False
    try:
        st = proc_stat(agent[0])
        if not st or st[4] != agent[1]:
            return False
        signal.pidfd_send_signal(pidfd, signal.SIGSTOP)
        end = time.monotonic() + 1
        while True:
            st = proc_stat(agent[0])
            if not st or st[4] != agent[1]:
                return False
            if st[0] == "T":
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.02)
    except (AttributeError, OSError):
        return False
    finally:
        os.close(pidfd)


def end_old(address, space, created_ms, pid, tries=CLOSE_TRIES, pause=CLOSE_PAUSE,
            allowed_roles=(RETIRED_ROLE,)):
    """End the old terminal `address` and remove its core record. Fail closed unless `hc get` confirms the exact
    address, space, PID, creation time and allowed role. Return True when it is gone or removed."""
    if not (isinstance(address, str) and address and isinstance(space, str) and space
            and _valid_pid(pid) and _valid_created_ms(created_ms)):
        return False
    for attempt in range(tries):
        state, term = core_get(address)
        if state == "not_found":
            return True
        if state == "ok":
            if not verify_old_terminal(term, address, space, pid, created_ms, allowed_roles=allowed_roles):
                return False
            if term.get("state") != "finished":
                hc("kill", address, "--json", timeout=30)
            if remove_when_finished(address, space, created_ms=created_ms, pid=pid, allowed_roles=allowed_roles):
                return True
        if attempt + 1 < tries:
            time.sleep(pause)
    return False


def read_receipt(stream, seconds):
    """A single byte, EOF, or a bounded timeout. No buffered line read."""
    try:
        return os.read(stream.fileno(), 1) if select.select([stream], [], [], seconds)[0] else b""
    except (ValueError, OSError):
        return b""


def send_receipt(value):
    try:
        return os.write(sys.stdout.fileno(), value) == len(value)
    except (ValueError, OSError):
        return False


def sender_in_scope(address, pid, agent, sender):
    """The parent must be this handoff script under the original terminal root, not a PID from a file."""
    parent = os.getppid()
    if not (_valid_agent(sender) and sender[0] == parent and alive(*sender)
            and address == os.environ.get("HC_TERMINAL_ID") and can_stop_agent(agent, pid)
            and agent_process(pid) == tuple(agent)):
        return
    argv = proc_argv(parent)
    argv = argv[1:]
    while argv and argv[0] in ("-u", "-B", "-E", "-I", "-s", "-O"):
        argv = argv[1:]
    if not argv or argv[0].startswith("-") or "--file" not in argv[1:] or proc_exe(parent) != os.path.realpath(sys.executable):
        return
    script = os.path.join(f"/proc/{parent}/cwd", argv[0])
    return os.path.realpath(script) == os.path.realpath(__file__)


def watchdog(spec):
    if not isinstance(spec, list) or len(spec) != 9:
        return EXIT["usage"]
    address, space, pid, created_ms, agent, sender, jobs, limit, standby = spec
    if not (type(standby) is int and 0 < standby <= MAX_STANDBY and type(limit) is int and limit > 0
            and isinstance(jobs, list) and all(_valid_agent(j) for j in jobs)
            and sender_in_scope(address, pid, agent, sender)):
        return EXIT["usage"]
    state, term = core_get(address)
    if (state != "ok" or term.get("state") != "live"
            or not verify_old_terminal(term, address, space, pid, created_ms)
            or not alive(*sender) or os.getppid() != sender[0]):
        return EXIT["usage"]

    # The ordinary subprocess pipes belong to this handoff and this child.
    if not send_receipt(b"R"):
        return EXIT["send_failed"]
    if read_receipt(sys.stdin.buffer, standby) not in (b"D", b"F"):
        return EXIT["send_failed"]  # The acceptance entry keeps the recovery instructions.
    state, term = core_get(address)
    if state != "ok" or not verify_old_terminal(term, address, space, pid, created_ms, (RETIRED_ROLE,)):
        return EXIT["close_failed"]
    if not send_receipt(b"A"):
        return EXIT["close_failed"]
    if not jobs:  # A close retry must not take down the still-reporting sender.
        deadline = time.monotonic() + REMOVE_SECONDS
        while alive(*sender) is not False:
            if time.monotonic() >= deadline:
                return EXIT["close_failed"]
            time.sleep(0.2)
    end = time.monotonic() + limit
    while any(alive(*job) is not False for job in jobs):
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(JOB_POLL, remaining))
    return EXIT["done"] if end_old(address, space, created_ms, pid) else EXIT["close_failed"]


def abort_watchdog(watch):
    if watch is not None:
        for stream in (watch.stdin, watch.stdout):
            try:
                stream.close()  # EOF is not a delivery result.
            except (OSError, ValueError):
                pass


def release_watchdog(watch, outcome):
    """Report a delivery result to this child only. Require its confirmation."""
    try:
        if outcome not in (b"D", b"F") or watch.poll() is not None:
            return False
        watch.stdin.write(outcome)
        watch.stdin.flush()
        return read_receipt(watch.stdout, WATCHDOG_READY_SECONDS) == b"A"
    except (OSError, ValueError):
        return False
    finally:
        abort_watchdog(watch)


def start_watchdog(me, workspace, created_ms, pid, agent, jobs=(), limit=JOB_LIMIT, timeout=0):
    """Start a child in its own session. No helper takes descriptors or sends process signals."""
    sender = proc_stat(os.getpid())
    if not (sender and can_stop_agent(agent, pid) and _valid_created_ms(created_ms)):
        return None
    spec = [me, workspace, pid, created_ms, agent, [os.getpid(), sender[4]],
            [[j["pid"], j["start"]] for j in jobs], limit, min(MAX_STANDBY, timeout + 2 * ASK_GRACE + SEND_SECONDS + REMOVE_SECONDS)]
    watch = None
    try:
        watch = subprocess.Popen([sys.executable, os.path.join(HERE, "handoff.py"), WATCHDOG_FLAG, json.dumps(spec)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 start_new_session=True, bufsize=0)
        if read_receipt(watch.stdout, WATCHDOG_READY_SECONDS) == b"R" and watch.poll() is None:
            return watch
    except (OSError, ValueError):
        pass
    abort_watchdog(watch)
    return None


def matches_role(address, workspace, old, role):
    state, term = core_get(address)
    return (state == "ok" and term.get("state") == "live"
            and verify_old_terminal(term, address, workspace, old.get("pid"), old.get("created_ms"), (role,)))


def set_role(address, workspace, old, previous, new):
    if not matches_role(address, workspace, old, previous):
        return False
    code, data, _ = hc("label", address, f"skill.role={new}", timeout=20)
    return not code and not core_error_kind(data) and matches_role(address, workspace, old, new)


def capture_question(me, path, old, workspace):
    """Return (copied, recovery note). A recovery note vetoes both kinds of automatic close."""
    state, term = core_get(me)
    if (state != "ok" or not verify_old_terminal(term, me, workspace, old.get("pid"), old.get("created_ms"),
                                                  (RETIRED_ROLE,))):
        return False, f"Inspect {me} for an unanswered question; status unavailable"
    info = term.get("status")
    status = info.get("state") if isinstance(info, dict) else None
    if status in ("working", "idle", "done"):
        return False, ""
    if status != "blocked":
        return False, f"Inspect {me} for an unanswered question; status unknown"
    try:
        screen = clip(core_screen(me, 40, strict=True).strip(), 3000).replace("```", "'''")
        if not screen:
            raise ValueError("empty screen")
        body = (f"\n{QUESTION_SECTION}\n\nThe question or approval in {me} belongs to the new coordinator."
                f"\n\n```\n{screen}\n```\n")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        write_file(path, cut_section(text, QUESTION_SECTION).rstrip("\n") + "\n" + body)
    except (OSError, ValueError):
        return False, f"Read the original unanswered question in {me}; no verified copy exists"
    return True, ""


def start_folder(found, me):
    """The start folder of the calling coordinator: the --cwd of the new coordinator.

    The shell tool of a Claude Code or Pi coordinator keeps the folder of its last `cd`, so os.getcwd() of this
    command can be a subfolder. The folder of the agent process comes from these sources, in this order:
    - herdr-core, a terminal that the owner opened by hand (not spawned_terminal): the working folder of the agent
      process (agent_folder). `cwd` of `hc get` is there the folder of the shell at its start, and the owner can `cd`
      before the start of the agent. It stays the value when agent_folder gives no folder, for example on macOS.
    - herdr-core: `cwd` of the `hc get` record of the own terminal, the folder that the terminal started in. For a
      terminal of spawn.py it is the --cwd that spawn.py gave the agent.
      Not `foreground.cwd`: it is the folder of the process that holds the terminal at this moment.
    - Herdr 1: `cwd` of the skill record, the --cwd that spawn.py gave the agent. It cannot change after the launch.
      Then, for an init.py record (it has no `cwd`), `cwd` of `herdr agent get`. Herdr gives there the last
      OSC 7 folder that the pane reported, else the folder of the shell of the pane, so it can move after the launch.
      Not `foreground_cwd`: Herdr can give the folder of another process of the foreground job, such as this one.
    A source is read only when the sources before it give no folder. A value that is not a dict gives no folder.
    With no folder from these sources, os.getcwd() stays.
    """
    if found["backend"] == "core":
        record = found.get("record")
        if isinstance(record, dict) and not spawned_terminal(record):
            folder = agent_folder(record.get("pid"))
            if folder:
                return folder
        sources = (lambda: record,)
    else:
        sources = (lambda: read_record(me), lambda: agent_info(me))
    for source in sources:
        data = source()
        folder = data.get("cwd") if isinstance(data, dict) else None
        if isinstance(folder, str) and folder:
            return folder
    return os.getcwd()


def spawn_output(lines):
    """Return the first pane record in these output lines, or None."""
    for line in lines:
        try:
            out = json.loads(line)
        except ValueError:
            continue
        if isinstance(out, dict) and isinstance(out.get("pane_id"), str) and out["pane_id"]:
            return out
    return None


def spawn(opts, harness, cwd, handoff_file):
    """Start the new coordinator in `cwd`, the start folder of the caller (start_folder). spawn.py writes
    `handoff_file` into the record of the new coordinator: its role models section counts for that session."""
    cmd = [sys.executable, os.path.join(HERE, "spawn.py"), "--harness", harness, "--role", "coordinator",
           "--cwd", cwd, "--handoff-file", handoff_file]
    for key in ("account", "model", "thinking"):
        if opts[key]:
            cmd += [f"--{key}", opts[key]]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        fail(f"cannot start spawn.py: {exc}", EXIT["spawn_failed"])
    sys.stderr.write(p.stderr)
    code = p.returncode
    out = spawn_output(reversed(p.stdout.splitlines()))
    if not out and harness == "agy":
        prefix = CONTRACT["spawn"]["started_line_prefix"]
        out = spawn_output(line[len(prefix):] for line in p.stderr.splitlines() if line.startswith(prefix))
        code = code or SPAWN_EXIT["failed"]  # The early marker identifies a candidate for rollback, not a ready pane.
    if out:
        return out["pane_id"], out.get("name"), code
    fail(f"spawn.py exit {p.returncode} without a pane ID. Inspect panes.py before retrying; "
         "no work prompt was sent.", EXIT["spawn_failed"])


def start_prompt(path, me):
    return (f"Request {uuid.uuid4().hex}. Read the handoff file {path}. Prepare to take over as coordinator from pane {me} "
            f"and to supervise any open task panes that the file lists. Reply with one line that starts with {MARKER} and "
            "names your first next step. Then end the turn and wait for the second prompt; do not start the work yet.")


def accepted(stdout):
    """True when the reply part of the ask.py output has a line that starts with the marker."""
    return any(line.strip().startswith(MARKER) for line in ask_reply(stdout).splitlines())


def ask(pane, prompt, timeout, grace=ASK_GRACE):
    """Return (exit code, stdout) of ask.py, or (None, cause) when ask.py did not end or did not start."""
    cmd = [sys.executable, os.path.join(HERE, "ask.py"), pane, "--text", prompt, "--timeout", str(timeout)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + grace)
    except subprocess.TimeoutExpired:
        return None, f"ask.py did not end within {timeout + grace} seconds"
    except OSError as exc:
        return None, f"ask.py did not start: {exc.strerror}"
    sys.stderr.write(p.stderr or "")
    return p.returncode, p.stdout


class AcceptanceCloseError(OSError):
    """The acceptance write completed, but the journal did not confirm close."""


def lock_journal(f, record_file, wait=JOURNAL_WAIT):
    """Take the exclusive lock of the open journal `f` within `wait` seconds, else raise OSError."""
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise OSError(f"the journal {record_file} stayed busy for {wait} seconds: "
                              "another process holds its lock") from None
            time.sleep(JOURNAL_POLL)


def record_handoff(path, me, pane, name, status, cause=None, roles=None, account=None):
    """Append one line to handoffs.jsonl beside the handoff file. Status: recorded, or failed with a cause."""
    record_file = os.path.join(os.path.dirname(path), "handoffs.jsonl")
    entry = {"time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "old_pane_id": me, "new_pane_id": pane, "new_name": name, "handoff_file": path, "status": status}
    if roles is not None:
        entry["roles"] = roles
    if account is not None:
        entry["account"] = account
    if status == "recorded":
        entry["recovery"] = (f"Work delivery to {pane} is unconfirmed at acceptance. If {me} remains open, "
                             f"inspect {pane}, this journal, remaining jobs and unanswered questions in {me} before manual close. "
                             f"A lost sender or expired watch cannot authorize closure. Never resume {me}.")
    if cause:
        entry["cause"] = cause
    line = (json.dumps(entry) + "\n").encode("utf-8")
    appended, cut_failed = False, None
    try:
        with open(record_file, "ab", buffering=0) as f:
            # Each handoff of this directory appends to this journal. The exclusive lock holds from the size read to
            # the close, so a rollback cuts only this entry and no entry of another handoff.
            lock_journal(f, record_file)
            # A short write is no failure: write the rest in a loop. On a failure after a partial write, cut the file
            # back to its size before, so no partial line stays for the next append to join.
            size, view = os.fstat(f.fileno()).st_size, memoryview(line)
            try:
                while view:
                    count = f.write(view)
                    if not count:
                        raise OSError("incomplete journal append")
                    view = view[count:]
            except BaseException as exc:
                if len(view) < len(line):
                    try:
                        f.truncate(size)
                    except OSError as cut:
                        cut_failed = OSError(f"{exc or type(exc).__name__}; the rollback failed too ({cut}): "
                                             f"{record_file} can hold a partial line after byte {size}. "
                                             "Inspect the journal.")
                        raise cut_failed from exc
                raise
            appended = True
    except BaseException as exc:
        if cut_failed is not None and exc is not cut_failed:
            # The close failed after the failed rollback: the partial line stays the main error.
            raise OSError(f"{cut_failed} The journal close failed too ({exc or type(exc).__name__}).") from cut_failed
        if not appended or status != "recorded":
            raise
        # The complete acceptance entry is visible. A close error cannot undo ownership.
        raise AcceptanceCloseError(str(exc)) from exc
    return record_file


def second_prompt(path, record_file, me, question=False, kept=False, notes=()):
    extra = (f" The handoff file now also has the section \"{QUESTION_SECTION[3:]}\": that question is yours."
             if question else "")
    if notes:
        old = f"Leave retired pane {me} open. Inspect it without resuming the old agent."
    elif kept:
        old = (f"The previous coordinator pane {me} is stopped. Inspect its listed jobs and outputs if it stays open. "
               f"See \"{JOBS_SECTION[3:]}\" in the handoff file; do not resume the old agent.")
    else:
        old = f"The handoff requests closure of the previous coordinator pane {me} after work delivery."
    note = f" Recovery notes: {'; '.join(notes)}." if notes else ""
    return (f"Request {uuid.uuid4().hex}. The handoff is recorded in {record_file}. {old} "
            f"Continue the work of the handoff file {path}.{extra}{note}")


def send_second(pane, prompt):
    """Send the prompt with ask.py. Return (True, "") when the new coordinator works on it, and (True, "question")
    when it has the prompt and waits on a question or an approval.

    Success: exit 124 (delivered, the turn still works after SEND_SECONDS), exit 0 with a new reply, or exit 4 whose
    first prefixed line starts with BLOCKED_PREFIX (sent, then a question). Exit 4 with NOT_SENT_PREFIX or with
    neither prefix (not sent), a busy pane (3), no turn (5), an API error (6 or the note of exit 0), a hung or
    missing ask.py and every other result are failures. The markers count only before the reply line.
    """
    code, out = ask(pane, prompt, SEND_SECONDS)
    if code is None:
        return False, out
    if code == ASK_EXIT["timeout"]:
        return True, ""
    if code == ASK_EXIT["reply"]:
        return (True, "") if ask_reply(out) else (False, "ask.py returned no fresh reply")
    if code == ASK_EXIT["blocked"]:
        # ask.py prints its prefixed line before the screen tail, so the first one decides.
        head = out.partition(REPLY_LINE)[0]
        first = next((line for line in head.splitlines() if line.startswith((NOT_SENT_PREFIX, BLOCKED_PREFIX))), "")
        if first.startswith(BLOCKED_PREFIX):
            return True, "question"
        return False, "ask.py exit 4, the new coordinator waits on a question or an approval"
    return False, f"ask.py exit {code}"


def remove_when_finished(address, space, seconds=REMOVE_SECONDS, pause=1.0, created_ms=None, pid=None,
                         allowed_roles=(RETIRED_ROLE, "coordinator")):
    """The helper: wait until the terminal `address` is finished or gone, then remove its record from the core.

    It runs `hc rm` one time, and only when `hc get` shows the state "finished" and exact terminal identity (address,
    space, PID, creation time and allowed role). Fail closed when identity fields are missing or changed.
    Return True when it ran `hc rm`."""
    if not (isinstance(address, str) and address and isinstance(space, str) and space
            and _valid_pid(pid) and _valid_created_ms(created_ms)):
        return False
    end = time.monotonic() + seconds
    while True:
        code, data, raw = hc("get", address, "--json", timeout=20)
        if core_error_kind(data) == "not_found":
            return False
        if code == 0 and isinstance(data, dict) and data.get("state") == "finished":
            term = dict(data, address=data.get("address") or address)
            if not verify_old_terminal(term, address, space, pid, created_ms, allowed_roles=allowed_roles):
                return False
            hc("rm", address, "--json", timeout=20)  # housekeeping: a failed removal changes nothing
            return True
        remaining = end - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(pause, remaining))


# Starts the command of its arguments in a new session and exits at once (a double fork). So the helper is no
# descendant of the caller: Claude Code ends the process tree of its background command when the terminal dies,
# and a new session alone does not take the helper out of that tree. No signal ever goes to the helper: after a
# failed kill it sees a live terminal, removes nothing and ends after REMOVE_SECONDS.
DETACH = ("import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True, "
          "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")


def start_removal(address, space, created_ms, pid=None):
    """Start the helper outside the process tree of this command. Best effort: every error is ignored."""
    if not (_valid_pid(pid) and _valid_created_ms(created_ms)):
        return
    code = ("import sys; sys.path.insert(0, {here!r}); import handoff; "
            "handoff.remove_when_finished(sys.argv[2], sys.argv[1], created_ms={created!r}, pid={pid!r})").format(
                here=HERE, created=created_ms, pid=pid)
    try:
        mid = subprocess.Popen([sys.executable, "-c", DETACH, sys.executable, "-c", code, space, address], cwd=HERE,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return  # housekeeping: the handoff still closes this terminal
    try:
        mid.wait(timeout=10)
    except (OSError, subprocess.SubprocessError):
        try:
            mid.kill()  # a hung intermediate does not stay
            mid.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def rollback(found, workspace, me, pane, name, started):
    """Close only this uncommitted candidate. A name, a stale record or a role label alone is insufficient."""
    if pane == me or not name or not workspace:
        return False
    expected = dict(pane_id=pane, owner_pane_id=me, workspace_id=workspace, name=name, role="coordinator", session="primary")

    def belongs(record):
        return (isinstance(record, dict) and not record.get("self") and all(record.get(k) == v for k, v in expected.items())
                and isinstance(record.get("created_at_epoch"), (int, float)) and record["created_at_epoch"] >= started)

    def closed():
        if belongs(read_record(pane)):
            remove_record(pane)
        return True

    if found["backend"] == "core":
        state, term = core_get(pane)
        if state == "not_found":
            return closed()
        if (state != "ok" or term.get("address") != pane or term.get("parent") != me or term.get("name") != name
                or (term.get("labels") or {}).get("herdr.space") != workspace
                or (term.get("labels") or {}).get("skill.role") != "coordinator"):
            return False
        record = core_record(term)
    else:
        code, data, _ = herdr("pane", "get", pane, timeout=20)
        if error_code(data) == "pane_not_found":
            return closed()
        live = ((data or {}).get("result") or {}).get("pane") or {}
        if code or live.get("pane_id") != pane or live.get("workspace_id") != workspace:
            return False
        record = read_record(pane)
    if not belongs(record):
        return False
    if found["backend"] == "core":
        hc("kill", pane, "--json", timeout=30)
        deadline = time.monotonic() + ROLLBACK_SECONDS
        while True:
            state, after = core_get(pane)
            if state == "not_found":
                break
            if state == "ok":
                if (after.get("created_ms") != term.get("created_ms") or after.get("parent") != me
                        or after.get("name") != name):
                    return False
                if after.get("state") == "finished":
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(ROLLBACK_POLL, remaining))
    else:
        code, data, _ = herdr("pane", "close", pane, timeout=30)
        if (code or error_code(data)) and error_code(data) != "pane_not_found":
            return False
        _, data, _ = herdr("pane", "get", pane, timeout=20)
        if error_code(data) != "pane_not_found":
            return False
    return closed()


def restore_previous(found, me, workspace, old, saved):
    """Called only before ownership commitment, after verified candidate closure."""
    if found["backend"] == "core":
        if not matches_role(me, workspace, old, RETIRED_ROLE):
            return False
    else:
        code, data, _ = herdr("pane", "get", me, timeout=20)
        live = ((data or {}).get("result") or {}).get("pane") or {}
        if code or live.get("pane_id") != me or live.get("workspace_id") != workspace:
            return False
    try:
        write_record(me, saved)
    except OSError:
        return False
    return (read_record(me) == saved and (found["backend"] != "core"
            or set_role(me, workspace, old, RETIRED_ROLE, "coordinator")))


def close_previous(found, me, workspace, pane, agent=None, can_stop=False, retired_label_ok=False, *, outcome):
    """Only the caller may retire itself. Never restore coordinator authority after a committed transfer.

    When the close fails on a verified terminal-root agent whose identity still matches, stop the agent and start a
    verified close-retry watchdog; report actual stop and watchdog readiness honestly."""
    if outcome not in (b"D", b"F"):
        fail(f"No work delivery result. Leave {me} open; inspect {pane}.", EXIT["send_failed"])
    core = found["backend"] == "core"
    old = found.get("record") or {}
    old_pid = old.get("pid")
    old_created_ms = old.get("created_ms")
    allowed = (RETIRED_ROLE,) if retired_label_ok else (RETIRED_ROLE, "coordinator")
    if core and _valid_pid(old_pid) and _valid_created_ms(old_created_ms):
        start_removal(me, workspace, old_created_ms, old_pid)
    detail = "could not verify the original pane"
    identity_changed = False
    for attempt in range(3):  # at most two close requests; the last read reconciles an uncertain receipt
        if core:
            state, term = core_get(me)
            if state == "not_found" or (state == "ok" and term.get("state") == "finished"):
                return
            if state == "ok":
                if (term.get("state") != "live"
                        or not verify_old_terminal(term, me, workspace, old_pid, old_created_ms,
                                                   allowed_roles=allowed)):
                    identity_changed = True
                    detail = "terminal identity or role changed"
                    break
            else:
                identity_changed = True
                detail = "could not verify the original pane"
                break
        else:
            code, data, _ = herdr("pane", "get", me, timeout=20)
            if error_code(data) == "pane_not_found":
                return
            live = ((data or {}).get("result") or {}).get("pane") or {}
            if code or live.get("pane_id") != me or live.get("workspace_id") != workspace:
                identity_changed = True
                break
        if attempt == 2:
            break
        if core:
            code, data, detail = hc("kill", me, "--json", timeout=30)
            err = core_error_kind(data)
        else:
            code, data, detail = herdr("pane", "close", me, timeout=30)
            err = error_code(data)
        if (not code and not err) or err in ("pane_not_found", "not_found"):
            return
    stop_note = ""
    retry = ""
    if core and not identity_changed:
        did_stop = freeze(agent) if (retired_label_ok and can_stop and can_stop_agent(agent, old_pid)) else False
        if did_stop:
            stop_note = f" The agent of {me} is stopped."
        elif _valid_agent(agent) and alive(agent[0], agent[1]):
            stop_note = f" The agent of {me} was not stopped."
        watch = (start_watchdog(me, workspace, old_created_ms, old_pid, agent)
                 if retired_label_ok and can_stop and can_stop_agent(agent, old_pid) else None)
        if watch and release_watchdog(watch, outcome):
            retry = " A detached watchdog accepted the close retry."
        else:
            retry = f" Automatic retry unconfirmed. Inspect {me} before a manual close."
    fail(f"could not confirm closure of old pane {me}: {detail[:200]}. Only {pane} owns the work."
         f"{stop_note}{retry} Stop here.", EXIT["close_failed"])


def main():
    if sys.argv[1:] == ["--check-caller"]:
        check_caller_only()
        return
    if sys.argv[1:2] == [WATCHDOG_FLAG] and len(sys.argv) == 3:
        try:
            spec = json.loads(sys.argv[2])
        except ValueError:
            sys.exit(EXIT["usage"])
        sys.exit(watchdog(spec))
    opts = parse(sys.argv[1:])
    found = require_backend("handoff", core=True)
    caller = check_core_caller(found) if found["backend"] == "core" else check_caller()
    # A background command can outlive the caller's turn. Serialize attempts from the same pane.
    with open(record_path(caller[0]) + ".handoff-lock", "a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail(f"a handoff from {caller[0]} is already running. Do not send another prompt.", EXIT["usage"])
        if not read_record(caller[0]):
            fail(f"pane {caller[0]} no longer owns the work", EXIT["usage"])
        transfer(opts, found, *caller)


def transfer(opts, found, me, workspace, own_harness):
    on_core = found["backend"] == "core"
    old_record = (found.get("record") or {}) if on_core else {}
    old_pid = old_record.get("pid")
    old_created_ms = old_record.get("created_ms")
    path, text = check_file(opts["file"])
    harness = opts["harness"] or own_harness
    if harness not in HARNESSES:
        fail(f"cannot tell the harness of pane {me} ({harness}); give --harness claude, pi or agy",
             EXIT["usage"])
    if opts["account"] and harness != "claude":
        fail(f"--account applies only to the harness claude, and pane {me} runs {harness}; give --harness claude",
             EXIT["usage"])

    # On herdr-core: inspect long commands of the own agent. Unsupported shell-parent sessions, gated outputs, or
    # failed watchdog preparation fall back to the bounded pre-transfer wait gate before spawning anything.
    agent = agent_process(old_pid) if on_core else None
    can_stop = can_stop_agent(agent, old_pid) if on_core else False
    jobs = []
    if on_core:
        coverage, jobs, detail = scan_jobs(agent)
        if coverage in ("unknown", "unsupported"):
            fail(f"job scan {coverage}: {detail}. Nothing started.", EXIT["jobs_running"])
    if jobs and not can_stop:
        wait_gate(jobs, opts["job_wait"])
        jobs = []
    else:
        gated = [j for j in jobs if j.get("plan") != "free"]
        if gated:
            wait_gate(gated, opts["job_wait"])
        jobs = remaining_jobs([j for j in jobs if j.get("plan") == "free"])

    watch = None
    if on_core and jobs:
        watch = start_watchdog(me, workspace, old_created_ms, old_pid, agent=agent, jobs=jobs,
                               limit=opts["job_limit"], timeout=opts["timeout"])
        if not watch:
            print(f"warning: could not prepare a ready watchdog for {len(jobs)} long command(s); "
                  "falling back to the wait gate before starting the new coordinator.", flush=True)
            wait_gate(jobs, opts["job_wait"])
            jobs = []

    started = time.time()
    saved = read_record(me)
    if not saved:
        abort_watchdog(watch)
        fail("cannot verify local coordinator record", EXIT["usage"])
    retirement_attempted = excluded = False
    pane, name, code = None, None, None
    try:
        append_panes(path, text, core_open_panes(workspace, me) if on_core else open_panes(workspace, me),
                     opts.get("role_models"), jobs_section(path, me, jobs, opts["job_limit"]),
                     free_review.state_on(saved, bind=False))
        pane, name, code = spawn(opts, harness, start_folder(found, me), path)
        if code:
            reason = "startup question" if code == SPAWN_EXIT["startup_question"] else "start failed"
            fail(f"spawn.py exit {code} ({reason}) for {pane} {name}",
                 EXIT["startup_question"] if code == SPAWN_EXIT["startup_question"] else EXIT["spawn_failed"])
        code, out = ask(pane, start_prompt(path, me), opts["timeout"])
        if code != 0 or not accepted(out):
            fail(f"no fresh {MARKER} from {pane} {name} ({out if code is None else f'ask.py exit {code}'})",
                 EXIT["not_accepted"])
        if watch and remaining_jobs(jobs) and watch.poll() is not None:
            fail("the prepared watchdog exited before ownership transferred", EXIT["record_failed"])
        if on_core:
            retirement_attempted = True
            if not set_role(me, workspace, old_record, "coordinator", RETIRED_ROLE):
                fail(f"cannot verify retirement of {me}. Inspect both panes and the journal.", EXIT["record_failed"])
        excluded = True
        try:
            os.unlink(record_path(me))  # Unlike best-effort cleanup, exclusion requires success.
            record_file = record_handoff(path, me, pane, name, "recorded", roles=opts["roles"], account=opts["account"])
        except AcceptanceCloseError:
            raise  # Do not roll back a complete acceptance entry.
        except OSError as exc:
            fail(f"cannot complete ownership record beside {path}: {exc}", EXIT["record_failed"])
    except AcceptanceCloseError as exc:
        abort_watchdog(watch)
        fail(f"Acceptance appended, but journal close failed: {exc}. Only {pane} owns the work. "
             f"No work prompt or close sent. Inspect {pane} and the journal beside {path}.", EXIT["send_failed"])
    except BaseException:
        abort_watchdog(watch)
        if pane:
            closed = rollback(found, workspace, me, pane, name, started)
            if not closed:
                print(f"Cannot verify rollback of {pane}. Inspect both panes and the journal; do not retry.", flush=True)
            else:
                if retirement_attempted and not excluded:
                    # The core may have applied the label before a timeout. Check before reporting recovery.
                    excluded = not read_record(me) or not matches_role(me, workspace, old_record, "coordinator")
                if excluded and not restore_previous(found, me, workspace, old_record, saved):
                    print(f"Candidate closed; cannot confirm restoration of {me}. Inspect its record and label.", flush=True)
                else:
                    print(f"Rolled back candidate {pane}. Check {me} before continuing.", flush=True)
        raise

    if on_core:
        # After the commit: the task panes of the caller now belong to the new coordinator (LAYOUT.md). A failure
        # prints one warning and changes nothing else.
        move_coordinator_links([me], pane)

    # The journal now assigns the work to the new pane. No outcome of the second send returns it to the caller.
    outcome = None
    kept = False
    notes = []
    question = False
    try:
        if on_core:
            question, recovery = capture_question(me, path, old_record, workspace)
            if recovery:
                notes.append(recovery)
            jobs = remaining_jobs(jobs)
            if jobs and not notes:
                kept = (watch is not None and watch.poll() is None and can_stop
                        and matches_role(me, workspace, old_record, RETIRED_ROLE) and freeze(agent)
                        and watch.poll() is None)
                if not kept:
                    notes.append(f"Job protection unconfirmed in {me}; inspect listed jobs and outputs before manual close")
            refresh_handoff_jobs(path, me, jobs, opts["job_limit"])
        ok, why = send_second(pane, second_prompt(path, record_file, me, question=question, kept=kept, notes=notes))
        if not ok:
            cause = f"second prompt: {why}; only {pane} owns the work. Inspect it before sending any input."
            try:
                record_handoff(path, me, pane, name, "failed", cause, roles=opts["roles"], account=opts["account"])
            except OSError as exc:
                fail(f"{cause} Cannot record the delivery failure in {record_file}: {exc}", EXIT["send_failed"])
            outcome = b"F"
            print(f"handoff failed: {cause}", flush=True)
        else:
            outcome = b"D"
            waits = " The new coordinator waits on a question or an approval." if why else ""
            print(f"work delivered: new pane {pane} {name}, record {record_file}.{waits}", flush=True)
    except OSError as exc:
        fail(f"Cannot confirm delivery during handoff to {pane}: {exc}", EXIT["send_failed"])
    finally:
        if outcome is None or not kept:
            abort_watchdog(watch)
        if outcome is None:
            print(f"No close authorized for {me}. Inspect {pane} and {record_file}; never repeat an uncertain send. "
                  f"Only {pane} owns the work.", flush=True)

    if kept and not release_watchdog(watch, outcome):
        notes.append(f"Automatic close unconfirmed for {me}; inspect its jobs before manual close")
    if notes:
        print(f"Cleanup: {'; '.join(notes)}. Inspect {pane} and {record_file}.", flush=True)
    elif not kept:
        try:
            close_previous(found, me, workspace, pane, agent, can_stop=can_stop, retired_label_ok=on_core, outcome=outcome)
        except SystemExit:
            if outcome != b"F":
                raise
            # close_previous already reported the independent cleanup failure.
    if outcome == b"F":
        sys.exit(EXIT["send_failed"])
    if notes:
        sys.exit(EXIT["close_failed"])


if __name__ == "__main__":
    main()

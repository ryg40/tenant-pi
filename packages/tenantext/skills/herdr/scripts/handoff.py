#!/usr/bin/env python3
"""Hand the work of this coordinator pane to a new coordinator, then close this pane.

Usage: handoff.py --file <handoff.md> [--harness claude|pi|agy] [--account 1|2|3] [--model NAME] [--thinking LEVEL]
                  [--timeout SECONDS] [--roles ROLE:HARNESS:MODEL[:THINKING],...] [--job-wait SECONDS]
                  [--job-limit SECONDS] [--allow-jobs PID[,PID...] --owner-word TEXT]
       handoff.py --check-caller
       handoff.py --reconcile (--file <handoff.md> | --attempt <id>)

1. Checks: inside Herdr, this pane is a coordinator (a record of init.py or spawn.py), and the
   handoff file exists and is not empty. A bad --roles or --account value fails first: each role of --roles must read
   back from its line of the section below with the same harness, account, model and level (a model ID with a colon:
   give its name of the model table). A model table that is not valid fails too. A failed check starts
   nothing. --account applies only when the harness of the new coordinator is claude, or to a model table name.
2. Appends the open task panes of the workspace to the handoff file. A rerun replaces that section.
   With --roles (the Role models choices of the owner, from role_set.py) it also writes the section
   "## Role models of the owner": the spawn.py inputs of each role. The harness field claude1, claude2 or claude3 gives
   `--harness claude --account 1`, `2` or `3` there. The roles reviewer2 to reviewer4 are the reviewer slots 2 to 4
   (the reviewer is slot 1); the section carries them, and the new coordinator gets them in force. Without --roles
   it removes that section. While the free review of this coordinator is on (free_review.py), it writes the section
   "## Free review" with `State: on.`; spawn.py puts that state into the record of the new coordinator. Else it
   removes that section, so a copied handoff file cannot turn the free review on.
3. Starts the new coordinator with spawn.py --role coordinator (model and thinking: the request,
   else models.json, as spawn.py resolves them). The harness defaults to the harness of the row when --model is a
   name of the model table (SPAWN.md, "Model table"), else to the harness of this pane.
   Claude: --account 1, 2 or 3 goes to spawn.py, which starts the program claude1, claude2 or claude3 in place of
   claude. Another harness takes --account only with a name of the model table in --model (one harness has it):
   --account then selects that account of its row.
   The new coordinator starts in the start folder of this pane, not in the last `cd` of its shell tool
   (start_folder).
4. The new pane reads the handoff but waits for a separate work prompt. Before the accepted reply is
   committed, a failure rolls back only this invocation's new coordinator. A failed rollback needs owner review.
   When no new coordinator stays, the handoff file gets its text of before the call again (its role models).
5. Publishing the marker after syncing acceptance transfers ownership. Send work once. Close only after the transcript proves delivery.
   On uncertainty the successor inspects both panes; the old coordinator never resumes work.

Linux file-output jobs can continue with a stopped terminal-root agent. A child of this handoff waits for a delivery
result on its private input pipe. Only then may it close the verified retired terminal at job end or the time limit.
Capture-dependent jobs use the bounded wait before spawn. With no job the running agent can run its exit hooks.
On Linux a verified stdio tool server of Pi (an MCP server) is no job. It ends with Pi.
On macOS all possible jobs wait before spawn. Only after a failed scan and with the owner's permission, retry with
--allow-jobs unknown --owner-word TEXT. This does not allow a job that a successful scan finds.
--allow-jobs with --owner-word lets the named commands of the refusal end with the pane, on the word of the owner. A PID
that the wait gate would not refuse (not scanned, or a file-output job that the watchdog keeps) exits with usage.

Exit codes: see the `handoff` entry of contract.json.
"""
import sys

if "--reconcile" in sys.argv:
    sys.dont_write_bytecode = True

import copy
import datetime
import fcntl
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _common import (CONTRACT, RETIRED_ROLE, ROLES, TASK_ROLES as PANE_TASK_ROLES, agent_info, clip, core_error_kind,  # noqa: E402
                     core_get, core_harness, core_record, core_role, core_role_tab, core_screen, core_terminals, error_code,
                     exit_codes, hc, herdr, herdr_app_pane, is_retired, live_agents, move_coordinator_links,
                     _mac_process, absent_pid, parent_pid, read_record, record_path, remove_record, require_backend, require_handoff_ready,
                     tabs, warn, write_record, LedgerError, handoff_wait, ledger_read, task_authority)
import free_review  # noqa: E402
import handoff_attempt as attempts  # noqa: E402
import handoff_text  # noqa: E402
import model_table  # noqa: E402

EXIT = exit_codes("handoff")
SPAWN_EXIT = exit_codes("spawn")
MARKER = CONTRACT["handoff"]["accepted_marker"]
ASK_EXIT = exit_codes("ask")
HARNESSES = ("claude", "pi", "agy")
# A work receipt does not require the turn to finish.
SEND_SECONDS = 45
# spawn.py: allow both backend probes, the creation lock and 30 seconds of slack.
# Core: two name/run attempts, a creation lookup and the readiness loop with a final poll.
CORE_START = 2 * 15 + 60 + 2 * (20 + 60) + 20 + (60 + 1 + 20)
# Herdr 1: layout (4 calls), lists (2), placement (4), rename, shell (40 polls and wrapper).
# Include two socket exchanges, the boot ID, shell sleeps and agent start. Pi can export limits.
HERDR1_START = 2 * 15 + 60 + (4 + 2 + 4 + 1 + 40 + 1) * 30 + 2 * 30 + 5 + 21 + 90
# Pi and agy look up models. Allow a question screen or, for agy, its longer first turn instead.
LAUNCH_SECONDS = {
    "core": {"pi": CORE_START + 60 + 20 + 30, "claude": CORE_START + 20 + 30,
             "agy": CORE_START + 60 + 420 + 30},
    "herdr1": {"pi": HERDR1_START + 60 + 30 + 30 + 30, "claude": HERDR1_START + 30 + 30,
               "agy": HERDR1_START + 60 + 420 + 30},
}
# ask.py ends by itself at --timeout; this extra time only guards against a hung ask.py.
ASK_GRACE = 300
# The generated sections of the handoff file, and its fence rule: handoff_text (shared with spawn.py, free_review.py).
from handoff_text import (JOBS_SECTION, JOBS_TEXT, NO_PANES, PANES_OUTRO, PANES_SECTION as SECTION,  # noqa: E402
                          QUESTION_SECTION, QUESTION_TEXT, ROLES_INTRO, ROLES_OUTRO, SCOUT_LINE, SLOTS_LINE, job_line,
                          pane_line, role_line)
from role_models_text import ACCOUNTS, EXTRA_SLOTS, ROLES_SECTION  # noqa: E402  (shared with spawn.py)
ROLES_HARNESSES = ("pi", "claude", "agy")
# The harness field of --roles for an account slot of claude: claude1, claude2 or claude3 (as the owner says it).
ROLES_ACCOUNTS = {f"claude{n}": n for n in ACCOUNTS}
# The task roles of --roles, and the reviewer slots 2 to 4 (reviewer2 to reviewer4; slot 1 is the reviewer).
TASK_ROLES = ("researcher", "scout", "worker", "reviewer", *EXTRA_SLOTS)
TASK_NAME = re.compile(r"-(%s)-[0-9]+\Z" % "|".join(PANE_TASK_ROLES))
# After `hc kill` of the own terminal the helper waits this long for the state "finished", then gives up.
REMOVE_SECONDS = 60
ROLLBACK_SECONDS, ROLLBACK_POLL = 10, 0.2
# The defaults of --job-wait (the wait gate) and --job-limit (the watchdog), in seconds.
JOB_WAIT = 10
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
    error = SystemExit(code)
    error.cause = msg
    raise error


def parse(argv):
    opts = {"file": None, "harness": None, "account": None, "model": None, "thinking": None, "timeout": "900",
            "roles": None, "job_wait": str(JOB_WAIT), "job_limit": str(JOB_LIMIT), "allow_jobs": None,
            "owner_word": None}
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
        if opts["harness"] and opts["harness"] != "claude" and not opts["model"]:
            fail(f"--account applies only to --harness claude, or to a name of the model table in --model, not to "
                 f"--harness {opts['harness']}", EXIT["usage"])
    for key in ("timeout", "job_wait", "job_limit"):
        try:
            opts[key] = int(opts[key])
        except ValueError:
            opts[key] = 0
        if opts[key] <= 0:
            fail(f"--{key.replace('_', '-')} must be a positive number of seconds", EXIT["usage"])
    allowed = opts["allow_jobs"]
    opts["allow_unknown"] = sys.platform == "darwin" and allowed == "unknown"
    if allowed is not None or opts["owner_word"] is not None:
        if opts["allow_unknown"]:
            allowed = None
        elif not allowed or not re.fullmatch(r"[1-9][0-9]{0,9}(,[1-9][0-9]{0,9})*", allowed):
            fail("--allow-jobs takes the PIDs of the refusal, joined by commas, with --owner-word", EXIT["usage"])
        if not (opts["owner_word"] or "").strip():
            fail("--allow-jobs needs --owner-word with the words of the owner that allow it", EXIT["usage"])
    opts["allow_jobs"] = frozenset(int(p) for p in allowed.split(",")) if allowed else frozenset()
    return opts


def parse_roles(value):
    """Parse `<role>:<harness>:<model>[:<thinking>],...` into [(role, harness, model, thinking or None, account
    or None)].

    The harness field claude1, claude2 or claude3 gives the harness claude and the account 1, 2 or 3. A bad form, an unknown
    role, a role two times, an empty field, a backtick, an unknown harness, an account on another harness or a fourth
    field that is no thinking level exits with usage. So does a role that does not read back from its section
    (check_read_back)."""
    out, parts = [], []
    for part in value.split(","):
        fields = part.split(":")
        if len(fields) not in (3, 4) or not all(f and f == f.strip() for f in fields):
            fail(f"bad --roles part {part!r}: give role:harness:model[:thinking]{table_hint(fields)}", EXIT["usage"])
        if any("`" in f for f in fields):
            fail(f"bad --roles part {part!r}: a field holds a backtick; give the model without quotes", EXIT["usage"])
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
        if len(fields) == 4 and fields[3] not in model_table.LEVELS:
            fail(f"bad --roles part {part!r}: {fields[3]} is no thinking level ({', '.join(model_table.LEVELS)})"
                 f"{table_hint(fields)}", EXIT["usage"])
        out.append((role, harness, model, fields[3] if len(fields) == 4 else None, account))
        parts.append(part)
    check_read_back(out, parts)
    return out


def owner_table():
    """The model table of the owner (model_table.load), or None without a table file. A table that is not valid exits
    with usage; the message names the file and the fault."""
    try:
        return model_table.load()
    except model_table.TableError as exc:
        fail(f"the model table is not valid: {exc}. Nothing started.", EXIT["usage"])


def table_name_of(table, model_id):
    """(table name, account, accounts of its row) for the exact model ID `model_id` of a row: its alias, plus the level
    for a slug with LEVEL_SLOT (agy). None when no row has that ID."""
    want = model_id.lower()
    for row in (table or {}).get("rows", []):
        for key, entry in row["accounts"].items():
            pattern = entry["model"].lower()
            for level in (row["thinking"] if model_table.LEVEL_SLOT in pattern else [""]):
                if pattern.replace(model_table.LEVEL_SLOT, level) == want:
                    return row["alias"] + level, key, len(row["accounts"])
    return None


def table_hint(fields):
    """A hint for a --roles part whose model ID holds a colon: the table name of the row that has the model ID of the
    fields after the harness (`fields[2:]`, or without the last field), else "". A table that is not valid gives ""."""
    try:
        table = model_table.load()
    except model_table.TableError:
        return ""
    for n in (len(fields), len(fields) - 1):
        found = table_name_of(table, ":".join(fields[2:n])) if n > 3 else None
        if found:
            name, account, count = found
            row = f" (account {account} of its row)" if count > 1 else ""
            return (f". The model table has the model ID {':'.join(fields[2:n])} as the name {name}{row}: give "
                    f"{fields[0]}:{fields[1]}:{name}")
    return ""


def check_read_back(role_models, parts):
    """Exit with usage unless each role of --roles reads back from its line of the section (spawn.section_roles, the
    reader of the new coordinator) with the same harness, account, model and thinking level, after the model table on
    both sides (model_table.normalize_inputs). A model and level whose joined text `model:thinking` is a model ID of
    the table is ambiguous, and exits too."""
    import spawn  # the reader of the section; spawn.py does not import this module
    table = owner_table()
    saved, spawn.TABLE = spawn.TABLE, table
    try:
        back = spawn.section_roles(roles_section(role_models)) or {}
    finally:
        spawn.TABLE = saved

    def final(inputs):
        return (inputs["harness"], inputs.get("account"), inputs.get("model"), inputs.get("thinking"))

    for (role, harness, model, thinking, account), part in zip(role_models, parts):
        whole = f"{model}:{thinking}" if thinking else None
        found = table_name_of(table, whole) if whole else None
        if found:
            fail(f"bad --roles part {part!r}: ambiguous; {whole} is the model ID of the model table name {found[0]}, "
                 f"and the part reads as the model {model} with the thinking level {thinking}. Give "
                 f"{role}:{part.split(':')[1]}:{found[0]}, or another model", EXIT["usage"])
        want = model_table.normalize_inputs(table, {"harness": harness, "account": account, "model": model,
                                                    "thinking": thinking})
        got = back.get(role)
        got = model_table.normalize_inputs(table, got) if got else None
        if got is None or got.get("unusable") or want.get("unusable") or final(got) != final(want):
            cause = ((got or {}).get("unusable") or want.get("unusable")
                     or "its line of the section does not read back with these values")
            fail(f"bad --roles part {part!r}: the role {role} does not reach the new coordinator ({cause})"
                 f"{table_hint(part.split(':'))}", EXIT["usage"])


def live_app(term):
    return (term.get("status") or {}).get("app")


class CallerGone(OSError):
    """Only confirmed absence counts as success during closure."""


def legacy_caller(me, workspace):
    """Herdr 1 has a tab label rather than a terminal role. Some versions omit the tab or process fields."""
    code, data, _ = herdr("pane", "get", me, timeout=15)
    if error_code(data) == "pane_not_found":
        raise CallerGone("caller pane is gone")
    pane = ((data or {}).get("result") or {}).get("pane") or {}
    if code or pane.get("pane_id") != me or pane.get("workspace_id") != workspace:
        raise OSError("caller pane or workspace changed")
    tab = pane.get("tab_id")
    label = None
    if tab:
        current = next((t for t in tabs(workspace, strict=True) if t.get("tab_id") == tab), None)
        if current is None:
            raise OSError("caller tab is missing")
        label = current.get("label")
    info = agent_info(me) or {}
    if info.get("pane_id") != me:
        raise OSError("caller agent is missing or changed")
    return dict(info, tab=tab, label=label)


def caller_facts(pane, space, record, live, harness):
    harness = "pi" if harness == "pi-bolt" else harness
    if harness not in HARNESSES:
        fail(f"cannot tell the harness of pane {pane}", EXIT["usage"])
    return pane, space, harness, record, copy.deepcopy(live)


def _refuse_task_role(pane, role):
    print(f"role={role} pane={pane} status=refused: this pane is a {role} pane", flush=True)
    sys.exit(EXIT["task_role"])


def check_caller(found, preflight=False):
    """Use the same authority and live harness for preflight and transfer. Pin facts before the first wait."""
    require_handoff_ready(found, "handoff")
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
            if preflight and role in PANE_TASK_ROLES:
                _refuse_task_role(address, role)
        if record and record_role == "coordinator" and record.get("workspace_id") == space:
            if label_role != "coordinator":
                print(f"role=coordinator pane={address} status=missing-label: "
                      "needs the explicit label skill.role=coordinator before handoff", flush=True)
                sys.exit(EXIT["usage"])
            return caller_facts(address, space, record, me, core_harness(me) or record.get("harness"))
        if preflight and label_role != "coordinator":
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
    if preflight and role in PANE_TASK_ROLES:
        _refuse_task_role(me, role)
    if role == "coordinator":
        try:
            info = legacy_caller(me, record.get("workspace_id"))
        except OSError as exc:
            fail(str(exc), EXIT["usage"])
        return caller_facts(me, record.get("workspace_id"), record, info, info.get("agent") or record.get("harness"))
    if preflight and shutil.which("herdr"):
        code, data, _ = herdr("pane", "get", me, timeout=15)
        pane = ((data or {}).get("result") or {}).get("pane") or {}
        if code == 0 and pane.get("tab_id") and pane.get("workspace_id"):
            my_tab = next((t for t in tabs(pane["workspace_id"]) if t.get("tab_id") == pane["tab_id"]), {})
            if my_tab.get("label") in PANE_TASK_ROLES:
                _refuse_task_role(me, my_tab["label"])
    print(f"role=none pane={me} status=needs-init: no coordinator record yet; run init.py first", flush=True)
    sys.exit(EXIT["usage"])


def check_caller_only():
    pane, _, harness, _, _ = check_caller(require_backend("handoff", core=True), preflight=True)
    print(f"role=coordinator pane={pane} status=ok harness={harness}", flush=True)


def record_absent(pane):
    try:
        os.lstat(record_path(pane))
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def verify_caller(core, me, workspace, old, saved, *, retired=False, excluded=False):
    """Only the role and local record may change, at their respective exclusion steps."""
    if core:
        state, live = core_get(me)
        if state == "not_found" or (state == "ok" and live.get("state") == "finished"):
            raise CallerGone("caller terminal is gone")
        if state != "ok" or live.get("state") != "live":
            raise OSError("caller terminal is not live or cannot be checked")
        labels = live.get("labels") or {}
        facts = {"address": (live.get("address"), me), "space": (labels.get("herdr.space"), workspace),
                 "role": (labels.get("skill.role"), RETIRED_ROLE if retired else "coordinator"),
                 "app": (live_app(live), live_app(old))}
    else:
        live = legacy_caller(me, workspace)
        facts = {key: (live.get(key), old.get(key)) for key in ("agent", "tab", "label")}
    for key in ("created_ms", "pid"):
        facts[key] = live.get(key), old.get(key)
    for key, (now, before) in facts.items():
        if now != before:
            raise OSError(f"caller {key} changed")
    record_ok = record_absent(me) if excluded else read_record(me) == saved
    if not record_ok:
        raise OSError("caller record changed")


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
        lines.append(pane_line(pid, names.get(pid, "-"), role or "-", p.get("agent_status") or "-",
                               p.get("cwd") or "-"))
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
        lines.append(pane_line(address, t.get("name") or "-", role or "-", (t.get("status") or {}).get("state") or "-",
                               t.get("cwd") or "-"))
    return lines


def refuse_pending(me, pane, role, record):
    if pane != me and role == "coordinator" and (record or {}).get("owner_pane_id") == me:
        fail(f"previous candidate {pane} is still present. Inspect its handoff record before another launch.",
             EXIT["usage"])


def cut_section(text, heading=SECTION):
    """The text without each span that handoff.py wrote for the section `heading`: its heading line, the lines of the
    section in the form of the writer (handoff_text.generated_span, each line whole), and the blank lines after them.
    A section runs from its heading line outside a fence up to the next line outside a fence that starts with `#`,
    where the readers end it (handoff_text.section_lines). The readers take the last copy, so each generated copy
    goes. Text after the span, before the next heading, stays in place. A section whose body only starts like a
    generated one stays whole, and so does each subheading. The fence state counts from the first line
    (handoff_text.next_fence), so a heading line inside a fenced block starts no cut; a cut starts and ends outside a
    fence, so the other lines keep their fences. The writer closes a fence that the notes leave open (append_panes),
    so the readers of the written file see the same fences."""
    lines = handoff_text.lines_of(text)
    flags = handoff_text.fenced_flags(lines)[0]
    kept, i = [], 0
    while i < len(lines):
        if not flags[i] and lines[i].rstrip() == heading:
            end = i + 1
            while end < len(lines) and (flags[end] or not lines[end].startswith("#")):
                end += 1
            span = handoff_text.generated_span(heading, [line.rstrip("\r\n") for line in lines[i + 1:end]])
            if span:
                i += 1 + span
                continue
        kept.append(lines[i])
        i += 1
    return "".join(kept)


def readers_of(text):
    """(the role models, the free review state) that the new coordinator reads from the handoff text: spawn.section_roles
    with the model table of the owner, as spawn.py loads it, and free_review.section_on."""
    import spawn  # the reader of the section; spawn.py does not import this module
    saved, spawn.TABLE = spawn.TABLE, owner_table()
    try:
        return spawn.section_roles(text), free_review.section_on(text)
    finally:
        spawn.TABLE = saved


def roles_section(role_models):
    """The section ROLES_SECTION for the parsed --roles value, or "" without one."""
    if not role_models:
        return ""
    lines = []
    for role, harness, model, thinking, account in role_models:
        lines.append(role_line(role, harness, model, thinking, account))
    roles = {r[0] for r in role_models}
    if "researcher" in roles and "scout" not in roles:
        lines.append(SCOUT_LINE)
    if roles & set(EXTRA_SLOTS):
        lines.append(SLOTS_LINE)
    body = "\n".join(lines)
    return f"\n{ROLES_SECTION}\n\n{ROLES_INTRO}\n\n{body}\n\n{ROLES_OUTRO}\n"


def append_panes(path, text, lines, role_models=None, jobs="", free=False):
    """Write the sections of the role models, the free review (`free`: its state is on), the open panes and the long
    commands (`jobs`, the text of jobs_section) at the end of the handoff file. Earlier generated copies of these
    sections go first (cut_section), so a copied free review section cannot turn it on; a section of the coordinator
    under such a heading stays, and so does text after a generated copy. A code fence that the notes leave open gets
    its closing line first: the readers skip fenced text (handoff_text.section_lines, the same fence rule).

    Before the write, the readers of the new coordinator read the new text (readers_of). When they read other role
    models or another free review state than the generated sections give, a section of the coordinator under the
    heading of the role models or of the free review gives them: exit with usage before the file changes and before
    the new coordinator starts, and name the heading."""
    body = "\n".join(lines) if lines else NO_PANES
    section = f"\n{SECTION}\n\n{body}\n\n{PANES_OUTRO}\n"
    # An older generated section goes in each case (a handoff file can be a copy of an earlier one).
    kept = text
    for heading in (SECTION, ROLES_SECTION, free_review.SECTION, JOBS_SECTION, QUESTION_SECTION):
        kept = cut_section(kept, heading)
    kept = kept.rstrip("\n") + "\n"
    closing = handoff_text.closing_line(kept)
    if closing:
        kept += closing + "\n"
    roles = roles_section(role_models)
    out = kept + roles + free_review.section(free) + section + jobs
    (got_roles, got_free), want_roles = readers_of(out), readers_of(roles)[0]
    for heading, got, want in ((ROLES_SECTION, got_roles, want_roles), (free_review.SECTION, got_free, bool(free))):
        if got != want:
            fail(f"the handoff file {path} has a section \"{heading[3:]}\" that handoff.py did not write, and the new "
                 "coordinator would read its lines as a choice of the owner. Rename that heading or move its text, then "
                 "run the handoff again. Nothing was started.", EXIT["usage"])
    try:
        write_file(path, out)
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
    """The working folder of the nearest agent up to the terminal process `root`.
    Return None without a clear match or without /proc, so start_folder uses the terminal record."""
    pid = os.getpid() if pid is None else pid
    seen = set()
    while isinstance(pid, int) and pid > 1 and pid not in seen:
        seen.add(pid)
        name = proc_comm(pid)
        if not name:
            return None
        # Claude Code gives both the background agent and its PTY host a version number as comm.
        # The host, the daemon and the original Claude above them do not own this session.
        if name == "claude" or re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", name):
            argv = proc_argv(pid)
            if not argv:
                return None
            command = argv[1] if len(argv) > 1 else None
            if command in ("bg-pty-host", "daemon"):
                return None
            if command == "bg-spare" and os.path.basename(argv[0]) == "claude":
                name = "claude"
        if name in HARNESSES:
            try:
                folder = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                return None
            return folder if os.path.isdir(folder) else None  # a deleted folder starts nothing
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


def unix_peer(inode):
    """The inode of the peer of one connected Unix stream socket, from Linux sock_diag. None when it has none."""
    # linux/unix_diag.h: NETLINK_SOCK_DIAG, SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST, UDIAG_SHOW_PEER.
    try:
        with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 4) as diag:
            diag.settimeout(0.2)
            diag.sendto(struct.pack("=IHHIIBBHIIIII", 40, 20, 1, 1, 0, socket.AF_UNIX, 0, 0,
                                    0xffffffff, inode, 4, 0xffffffff, 0xffffffff), (0, 0))
            data, sender = diag.recvfrom(1024)
        # nlmsghdr, unix_diag_msg and the UNIX_DIAG_PEER attribute. Another layout is no answer.
        layout = "=IHHIIBBBBIIIHHI"
        if len(data) < struct.calcsize(layout):
            return None
        size, kind, _, seq, _, family, typ, state, _, local, _, _, length, attr, peer = struct.unpack_from(layout, data)
    except (OSError, struct.error, OverflowError):
        return None
    if (sender == (0, 0) and size == len(data) and kind == 20 and seq == 1 and family == socket.AF_UNIX
            and typ == socket.SOCK_STREAM and state == 1 and local == inode and (length, attr) == (8, 2) and peer):
        return peer
    return None


def private_reader(pid, streams):
    """One thread in read on the first private stream, none on the other. Reject unknown and compat ABIs."""
    abi = {"x86_64": (62, b"0"), "aarch64": (183, b"63")}.get(os.uname().machine)
    if not abi:
        return None
    with open(f"/proc/{pid}/exe", "rb") as f:
        header = f.read(20)
    if len(header) != 20 or header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != abi[0]:
        return None
    reader = None
    for tid in os.listdir(f"/proc/{pid}/task"):
        with open(f"/proc/{pid}/task/{tid}/syscall", "rb") as f:
            fields = f.read().split()
        if fields[0] == abi[1]:
            if len(fields) != 9:
                return None
            fd = int(fields[1], 16)
            if fd in streams:
                if reader or fd != streams[0]:
                    return None
                reader = tid
    return reader


def diverted_stdio(pid, held):
    """Snapshot the SDK's redirected stdio. It saves stdin first, then stdout, with F_DUPFD_CLOEXEC."""
    targets = {fd: fd_target(pid, fd) for fd in sorted(map(int, os.listdir(f"/proc/{pid}/fd")))}
    if not all(targets.values()) or targets.get(0) != os.devnull or targets.get(1) != targets.get(2):
        return None
    sockets = {fd: int(s[8:-1]) for fd, s in targets.items() if fd != 2 and re.fullmatch(r"socket:\[[0-9]+\]", s)}
    links = {}
    for fd, inode in sockets.items():
        peer = unix_peer(inode)
        if peer in sockets.values():  # e.g. the event loop's own socket pair
            continue
        if not peer:
            return None
        links[fd] = (inode, peer)
    if 1 not in links or len(links) != 3 or len({peer for _, peer in links.values()}) != 3:
        return None
    streams = list(links)[1:]
    for fd in streams:
        with open(f"/proc/{pid}/fdinfo/{fd}", "rb") as f:
            flags = next((line.split()[1] for line in f if line.startswith(b"flags:")), b"0")
        if not int(flags, 8) & os.O_CLOEXEC:
            return None
    reader = private_reader(pid, streams)
    if reader and {f"socket:[{peer}]" for _, peer in links.values()} <= held():
        return links, reader
    return None


def stdio_server_of(owner, pid):
    """Check Pi's live request and reply sockets, either on stdin/stdout or moved by the SDK."""
    def held():
        try:
            return {fd_target(owner, fd) for fd in os.listdir(f"/proc/{owner}/fd")}
        except OSError:
            return set()

    streams = [fd_target(pid, n) for n in (0, 1)]
    if streams[0] == os.devnull and (streams[1] or "").startswith("socket:") and streams[1] == fd_target(pid, 2):
        try:
            proof = diverted_stdio(pid, held)
            return proof is not None and proof == diverted_stdio(pid, held)
        except (OSError, ValueError, IndexError):
            return False
    if streams[0] == streams[1] or not all(re.fullmatch(r"socket:\[[0-9]+\]", s or "") for s in streams):
        return False
    peers = [unix_peer(int(s[8:-1])) for s in streams]
    if not all(peers) or not {f"socket:[{p}]" for p in peers} <= held():
        return False
    # Read both sides again: a peer that the owner closed in the meantime, or a changed stream, is no proof.
    return streams == [fd_target(pid, n) for n in (0, 1)] and {f"socket:[{p}]" for p in peers} <= held()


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
    if sys.platform == "darwin":
        # Only a confirmed exit releases the wait. Treat unreadable and reused PIDs as still at risk.
        return [j for j in jobs if not absent_pid(j["pid"])]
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
    return safe_program_name(name)


def safe_program_name(name):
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
    servers = proc_comm(agent[0]) == "pi"  # the stdio tool servers of Pi run in sessions of their own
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
        if (servers and table[pid][1] == agent[0] and own == pid and stdio_server_of(agent[0], pid)
                and (proc_stat(pid) or ())[1:] == table[pid][1:]
                and (proc_stat(agent[0]) or ())[3:] == table[agent[0]][3:] and proc_comm(agent[0]) == "pi"):
            # The server and the processes of its own session end with Pi. A descendant in one more session is
            # work that the server started apart from itself: it stays a job.
            inside = [pid]
            while inside:
                for kid in kids.get(inside.pop(), []):
                    (inside if table[kid][3] == own else candidates).append(kid)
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


# macOS: only exempt a configured tool with a live, private transport to this pane's agent.
def mac_launch(pid):
    """The executable and argv from the kernel, without shell splitting. Never print arguments."""
    import ctypes

    try:
        path = ctypes.create_string_buffer(4096)
        if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid, path, len(path)) <= 0:
            return None
        # CTL_KERN, KERN_PROCARGS2: argc, executable, padding, argv. Stop before the environment.
        mib = (ctypes.c_int * 3)(1, 49, pid)
        buf = ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX"))
        size = ctypes.c_size_t(len(buf))
        if ctypes.CDLL(None).sysctl(mib, 3, buf, ctypes.byref(size), None, 0) or size.value < 4:
            return None
        argc, = struct.unpack_from("=i", buf)
        if not 1 <= argc <= size.value:
            return None
        raw = buf[4:size.value].partition(b"\0")[2].lstrip(b"\0")
        argv = raw.split(b"\0", argc)
        if len(argv) == argc + 1:
            return os.fsdecode(path.value), tuple(map(os.fsdecode, argv[:-1]))
    except (AttributeError, OSError, ValueError):
        pass
    return None


def mac_agent(pid, harness):
    """Match the caller's verified core harness on its ancestor chain, not a job with a similar name."""
    launch = mac_launch(pid)
    if not launch:
        return False
    path, argv = launch
    if harness == "pi" and os.path.basename(path) == "node":
        return argv[0] in ("pi", "pi-bolt")  # Pi sets process.title, not the kernel name.
    return os.path.basename(path) == harness or path == os.path.realpath(shutil.which(harness) or "")


def mac_caffeinate(launch):
    if (not launch or launch[0] != "/usr/bin/caffeinate"
            or launch[1][0] not in ("caffeinate", "/usr/bin/caffeinate")):
        return False
    args = iter(launch[1][1:])
    for arg in args:
        if arg in ("-t", "-w"):
            if not re.fullmatch(r"[0-9]+", next(args, "")):
                return False
        elif not re.fullmatch("-[dimsu]+", arg):
            return False
    return True


def mac_server_commands(harness):
    """Match only literal, enabled stdio launches from the user file. We cannot verify project trust."""
    if harness == "pi":
        profile = os.environ.get("PI_CODING_AGENT_DIR") or os.path.expanduser("~/.pi/agent")
        path = os.path.join(profile, "mcp.json")
    else:
        profile = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
        path = os.path.join(profile, ".claude.json")
    try:
        if not os.path.isfile(path):
            return set()
        with open(path, encoding="utf-8") as f:
            entries = json.load(f).get("mcpServers")
    except (OSError, ValueError, AttributeError, RecursionError):
        return set()
    if not isinstance(entries, dict):
        return set()
    commands = set()
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.get("enabled", True) is not True or entry.get("type", "stdio") != "stdio":
            continue
        command, args = entry.get("command"), entry.get("args", [])
        if (isinstance(command, str) and command and "\0" not in command and isinstance(args, list)
                and all(isinstance(arg, str) for arg in args)):
            commands.add((command, *args))
    return commands


def mac_server_launch(pid, commands):
    launch = mac_launch(pid)
    if not launch:
        return False
    path, argv = launch
    for command, *args in commands:
        program = shutil.which(command)
        if not program:
            continue
        if argv[0] in (command, program) and argv[1:] == tuple(args):
            # The system /bin/sh dispatches to bash on macOS.
            if path == os.path.realpath(program) or (program == "/bin/sh" and path == "/bin/bash"):
                return True
        # An interpreter can prefix the script path.
        if (len(argv) == len(args) + 2 and argv[1] == program and argv[2:] == tuple(args)
                and os.path.basename(path) in ("node", "python3", "bash", "sh", "zsh")):
            return True
        # npx replaces argv with its npm exec title. Require the original argument count and a full,
        # unambiguous match to the configured words. Truncated titles and other npm options stay jobs.
        if (os.path.basename(program) == "npx" and path == os.path.realpath(shutil.which("node") or "")
                and len(argv) == len(args) + 2 and not any(argv[1:])):
            words = args[1:] if args and args[0] in ("-y", "--yes") else args
            if (words and not words[0].startswith("-") and all(re.fullmatch(r"[\w@./:=-]+", w) for w in words)
                    and argv[0] == "npm exec " + " ".join(words)):
                return True
    return False


def mac_channels(agent, candidates):
    """One bounded lsof read. Match reciprocal device and peer fields, not path names or FD numbers."""
    pids = ",".join(map(str, [agent, *candidates]))
    try:
        result = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", pids, "-d", "0-999999", "-F0pftdn"],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode or result.stderr or not result.stdout.endswith(b"\0\n"):
        return {}
    pid, links = None, {}
    for record in result.stdout.split(b"\0\n"):
        if record.startswith(b"p"):
            pid = int(record[1:]) if re.fullmatch(rb"p[0-9]{1,10}", record) else None
            continue
        match = re.fullmatch(rb"f([0-9]{1,10})\0t(PIPE|unix)\0d(0x[0-9a-f]+)\0n->(0x[0-9a-f]+)", record)
        if match and pid is not None:
            fd, kind, local, remote = match.groups()
            local, remote = int(local, 16), int(remote, 16)
            if local and remote:
                links.setdefault(pid, {})[int(fd)] = (kind, local, remote)
    held = {(kind, peer, local) for fd, (kind, local, peer) in links.get(agent, {}).items() if fd > 2}
    channels = {}
    for pid in candidates:
        streams = tuple(links.get(pid, {}).get(fd) for fd in (0, 1))
        if all(s in held for s in streams) and len({end for s in streams for end in s[1:]}) == 4:
            channels[pid] = streams
    return channels


def mac_helpers(harness, chain, table, jobs):
    """A failed tool check never removes a job. Check each descendant separately, parent before child."""
    if not jobs or harness not in ("pi", "claude"):
        return set()
    agent = next((p for p in reversed(chain) if mac_agent(p, harness)), None)
    if not agent:
        return set()
    candidates = []
    below = {agent}
    for job in jobs:
        pid = job["pid"]
        if table[pid][0] in below:
            candidates.append(pid)
            below.add(pid)
    if not candidates:
        return set()
    before = {pid: _mac_process(pid) for pid in below}
    if not before[agent] or before[agent][0] != table[agent][0]:
        return set()
    helpers = set()
    tools = {}
    first = mac_channels(agent, candidates)
    if first:
        commands = mac_server_commands(harness)
        second = mac_channels(agent, candidates)
    for pid in candidates:
        parent, _, name = table[pid]
        if not before[pid] or before[pid][0] != parent:
            continue
        if name == "caffeinate" and mac_caffeinate(mac_launch(pid)):
            helpers.add(pid)
        elif pid in first and first[pid] == second.get(pid):
            try:
                session = os.getsid(pid)
            except OSError:
                continue
            if parent == agent:
                if (harness == "pi" and session != pid) or not mac_server_launch(pid, commands):
                    continue
            elif tools.get(parent) != (session, first[pid]):
                continue
            tools[pid] = session, first[pid]
            helpers.add(pid)
    # Any ancestry change invalidates the proof, including a reused wrapper or agent PID.
    if not mac_agent(agent, harness) or any(_mac_process(p) != before[p] for p in helpers | {agent}):
        return set()
    return helpers


def mac_process_list():
    with subprocess.Popen(["/bin/ps", "-ww", "-axo", "pid=,ppid=,state=,ucomm="], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as ps:
        try:
            rows, errors = ps.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            ps.kill()
            raise
    if ps.returncode or errors:
        raise ValueError("ps could not list the processes")
    table, kids = {}, {}
    for line in rows.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 3 or not fields[0].isdigit() or not fields[1].isdigit():
            raise ValueError("incomplete process list from ps")
        pid, parent = map(int, fields[:2])
        if pid in table or pid > 2**31 - 1:
            raise ValueError("invalid process list from ps")
        name = fields[3].decode("utf-8", "replace").rstrip() if len(fields) == 4 else "-"
        table[pid] = parent, fields[2].startswith(b"Z"), name
        kids.setdefault(parent, []).append(pid)

    if ps.pid not in table or table[ps.pid][0] != os.getpid():
        raise ValueError("ps did not list its own process")
    return table, kids, ps.pid


def mac_jobs(root, harness=None):
    """Check the complete terminal tree, including siblings of the agent under an interactive shell."""
    for _ in range(2):
        table, kids, pid = mac_process_list()
        if all(parent <= 1 or parent in table for parent in kids):
            break
    else:
        raise ValueError("ps omitted a parent process")
    chain = []
    while True:
        if pid <= 1 or pid in chain or pid not in table or table[pid][1]:
            raise ValueError("ps does not show this command under the terminal process")
        chain.append(pid)
        if pid == root:
            break
        pid = table[pid][0]

    jobs, todo = [], [root]
    while todo:
        pid = todo.pop()
        for child in kids.get(pid, []):
            if child == root:
                raise ValueError("cycle in the terminal process list")
            todo.append(child)
        _, zombie, name = table[pid]
        if pid not in chain and not zombie:
            jobs.append({"pid": pid, "command": safe_program_name(name), "plan": "gate"})
    helpers = mac_helpers(harness, chain[2:], table, jobs)  # omit ps and handoff.py
    return [job for job in jobs if job["pid"] not in helpers]


def scan_jobs(agent, root=None, harness=None):
    if sys.platform == "darwin":
        try:
            jobs = mac_jobs(root, harness)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return "unknown", [], f"cannot check for running jobs on macOS ({exc})"
        return ("jobs_found" if jobs else "no_jobs"), jobs, ""
    if not sys.platform.startswith("linux"):
        return "unsupported", [], f"Linux /proc job protection is unavailable on {sys.platform}"
    try:
        jobs = long_commands(agent)
    except (OSError, ValueError, IndexError) as exc:
        return "unknown", [], str(exc)
    return ("jobs_found" if jobs else "no_jobs"), jobs, ""


def wait_gate(jobs, seconds, pause=JOB_POLL):
    """Wait until each command of `jobs` ends. Exit with jobs_running and the list when `seconds` pass first."""
    what = ("possible jobs of this pane" if sys.platform == "darwin"
            else "long command(s) of this pane whose output the pane holds (wait gate)")
    print(f"handoff waits up to {seconds} s for {len(jobs)} {what}: "
          + "; ".join(f"PID {j['pid']} `{j['command']}`" for j in jobs), flush=True)
    end = time.monotonic() + seconds
    while True:
        running = remaining_jobs(jobs)
        if not running:
            return
        remaining = end - time.monotonic()
        if remaining <= 0:
            reason = ("these processes can end with the pane: " if sys.platform == "darwin"
                      else "these long commands of this pane still run, and they end with the pane: ")
            fail(reason
                 + "; ".join(f"PID {j['pid']}" + (f" started {j['started']}" if "started" in j else "")
                             + f" `{j['command']}`" for j in running)
                 + ". Nothing was started. Wait for them (--job-wait SECONDS) or stop them on purpose, then run the "
                 "handoff again; or start such a command in a worker pane. Only on the word of the owner: "
                 "--allow-jobs " + ",".join(str(j["pid"]) for j in running) + " --owner-word \"<the words>\" lets them "
                 "end with the pane.", EXIT["jobs_running"])
        time.sleep(min(pause, remaining))


def jobs_section(path, me, jobs, limit):
    """The section JOBS_SECTION for the kept commands, or "" without one."""
    if not jobs:
        return ""
    lines = []
    for j in jobs:
        log = ", ".join(dict.fromkeys(j["out"]))
        lines.append(job_line(j["pid"], j["started"], j["command"], log))
    return f"\n{JOBS_SECTION}\n\n{JOBS_TEXT.format(me=me, limit=limit)}\n\n" + "\n".join(lines) + "\n"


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
            allowed_roles=(RETIRED_ROLE,), app=None):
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
                if live_app(term) != app or not record_absent(address):
                    return False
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
    if not isinstance(spec, list) or len(spec) != 10:
        return EXIT["usage"]
    address, space, pid, created_ms, agent, sender, jobs, limit, standby, app = spec
    if not (type(standby) is int and 0 < standby <= MAX_STANDBY and type(limit) is int and limit > 0
            and isinstance(jobs, list) and all(_valid_agent(j) for j in jobs)
            and sender_in_scope(address, pid, agent, sender)):
        return EXIT["usage"]
    state, term = core_get(address)
    if (state != "ok" or term.get("state") != "live" or live_app(term) != app
            or not verify_old_terminal(term, address, space, pid, created_ms)
            or (not jobs and (not is_retired(term) or not record_absent(address)))
            or not alive(*sender) or os.getppid() != sender[0]):
        return EXIT["usage"]

    # The ordinary subprocess pipes belong to this handoff and this child.
    if not send_receipt(b"R"):
        return EXIT["send_failed"]
    if read_receipt(sys.stdin.buffer, standby) != b"D":
        return EXIT["send_failed"]  # The acceptance entry keeps the recovery instructions.
    state, term = core_get(address)
    if (state != "ok" or term.get("state") != "live" or live_app(term) != app or not record_absent(address)
            or not verify_old_terminal(term, address, space, pid, created_ms, (RETIRED_ROLE,))):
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
    return EXIT["done"] if end_old(address, space, created_ms, pid, app=app) else EXIT["close_failed"]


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
        if outcome != b"D" or watch.poll() is not None:
            return False
        watch.stdin.write(outcome)
        watch.stdin.flush()
        return read_receipt(watch.stdout, WATCHDOG_READY_SECONDS) == b"A"
    except (OSError, ValueError):
        return False
    finally:
        abort_watchdog(watch)


def start_watchdog(me, workspace, created_ms, pid, agent, app, jobs=(), limit=JOB_LIMIT, timeout=0):
    """Start a child in its own session. No helper takes descriptors or sends process signals."""
    sender = proc_stat(os.getpid())
    if not (sender and can_stop_agent(agent, pid) and _valid_created_ms(created_ms)):
        return None
    spec = [me, workspace, pid, created_ms, agent, [os.getpid(), sender[4]],
            [[j["pid"], j["start"]] for j in jobs], limit,
            min(MAX_STANDBY, timeout + 2 * ASK_GRACE + SEND_SECONDS + REMOVE_SECONDS), app]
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
    return (state == "ok" and term.get("state") == "live" and live_app(term) == live_app(old)
            and verify_old_terminal(term, address, workspace, old.get("pid"), old.get("created_ms"), (role,)))


def set_role(address, workspace, old, previous, new):
    if not matches_role(address, workspace, old, previous):
        return False
    code, data, _ = hc("label", address, f"skill.role={new}", timeout=20)
    return not code and not core_error_kind(data) and matches_role(address, workspace, old, new)


def capture_question(me, path, old, workspace):
    """Return (copied, recovery note). A recovery note vetoes both kinds of automatic close."""
    state, term = core_get(me)
    if (state != "ok" or live_app(term) != live_app(old)
            or not verify_old_terminal(term, me, workspace, old.get("pid"), old.get("created_ms"), (RETIRED_ROLE,))):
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
        body = f"\n{QUESTION_SECTION}\n\n{QUESTION_TEXT.format(me=me)}\n\n```\n{screen}\n```\n"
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


def stop_launch(child):
    """Keep the caller's process group. Freeze parents before scanning, then kill from the leaves up."""
    def signal_helper(pid, parent, sig):
        # A helper can finish between the process list and the signal.
        if parent_pid(pid) != parent:
            return False
        try:
            # hc can start a core in its own session. Leave that entire subtree alone.
            if os.getsid(pid) != session:
                print(f"Warning: skipped launch helper {pid} in another session. Inspect the pane.", file=sys.stderr)
                return False
            os.kill(pid, sig)
            return True
        except ProcessLookupError:
            return False
        except OSError as exc:
            print(f"Warning: cannot stop launch helper {pid}: {exc}. Inspect the pane.", file=sys.stderr)
            return False

    parents = {}
    frontier = {child.pid}
    try:
        child.send_signal(signal.SIGSTOP)
        if child.returncode is not None:
            return
        session = os.getsid(child.pid)
        while frontier:
            if sys.platform == "darwin":
                _, kids, _ = mac_process_list()
                pairs = [(pid, parent) for parent in frontier for pid in kids.get(parent, ())]
            else:
                pairs = ((int(name), parent_pid(name)) for name in os.listdir("/proc") if name.isdigit())
            following = set()
            for pid, parent in pairs:
                if parent in frontier and pid > 1 and pid not in parents and signal_helper(pid, parent, signal.SIGSTOP):
                    parents[pid] = parent
                    following.add(pid)
            frontier = following
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Warning: cannot verify launch helpers: {exc}. Inspect the pane before retrying.", file=sys.stderr)
    finally:
        try:
            for pid, parent in reversed(parents.items()):
                signal_helper(pid, parent, signal.SIGKILL)
        finally:
            child.kill()


def launch(cmd, *, timeout):
    """Time the launcher, not its inherited pipes. Stream stderr and keep it for the early agy pane ID."""
    deadline = time.monotonic() + timeout
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        streams = [child.stdout, child.stderr]
        out, err = bytearray(), bytearray()
        drain_until = None
        try:
            while streams:
                if drain_until is None and child.poll() is not None:
                    drain_until = time.monotonic() + 5
                remaining = (drain_until or deadline) - time.monotonic()
                if remaining <= 0:
                    if drain_until is not None:
                        print("Warning: a launch process still holds the output open. Inspect the pane.", file=sys.stderr)
                        break
                    raise subprocess.TimeoutExpired(cmd, timeout)
                for stream in select.select(streams, [], [], min(0.5, remaining))[0]:
                    chunk = os.read(stream.fileno(), 65536)
                    if not chunk:
                        streams.remove(stream)
                    elif stream is child.stderr:
                        err.extend(chunk)
                        sys.stderr.write(chunk.decode(errors="replace"))
                        sys.stderr.flush()
                    else:
                        out.extend(chunk)
            code = child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            stop_launch(child)
            code = 124
        except BaseException:
            stop_launch(child)
            raise
    return subprocess.CompletedProcess(cmd, code, out.decode(errors="replace"), err.decode(errors="replace"))


def spawn(opts, harness, cwd, handoff_file, sid=None):
    """Start the new coordinator in the caller's start folder. Never mistake an early marker for readiness."""
    cmd = [sys.executable, os.path.join(HERE, "spawn.py"), "--harness", harness, "--role", "coordinator",
           "--cwd", cwd, "--handoff-file", handoff_file]
    if opts.get("attempt"):
        cmd += ["--handoff-attempt", opts["attempt"]]
    for key in ("account", "model", "thinking"):
        if opts[key]:
            cmd += [f"--{key}", opts[key]]
    if sid:
        cmd += ["--", "--session-id", sid]
    timeout = LAUNCH_SECONDS[opts.get("backend", "core")][harness]
    try:
        p = launch(cmd, timeout=timeout)
    except OSError as exc:
        fail(f"launch: cannot start spawn.py: {exc}", EXIT["spawn_failed"])
    code = p.returncode
    if code == 124:
        print(f"launch: spawn.py exceeded {timeout} seconds", flush=True)
    out = spawn_output(reversed(p.stdout.splitlines()))
    if not out and harness == "agy":
        prefix = CONTRACT["spawn"]["started_line_prefix"]
        out = spawn_output(line[len(prefix):] for line in p.stderr.splitlines() if line.startswith(prefix))
        code = code or SPAWN_EXIT["failed"]
    if out:
        return out["pane_id"], out.get("name"), code
    return None, None, code or SPAWN_EXIT["failed"]


def start_prompt(path, me):
    return (f"Request {uuid.uuid4().hex}. Read the handoff file {path}. Prepare to take over as coordinator from pane {me} "
            f"and to supervise any open task panes that the file lists. Reply with one line that starts with {MARKER} and "
            "names your first next step. Then end the turn and wait for the second prompt; do not start the work yet.")


def ask(pane, prompt, timeout, harness, sid, pin=None, grace=ASK_GRACE):
    """Validate the whole private receipt. No public ask.py output is a handoff receipt."""
    cmd = [sys.executable, os.path.join(HERE, "ask.py"), pane, "--text", prompt, "--timeout", str(timeout),
           "--handoff", json.dumps([harness, sid, pin])]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + grace)
    except subprocess.TimeoutExpired:
        return None, f"ask.py did not end within {timeout + grace} seconds"
    except OSError as exc:
        return None, f"ask.py did not start: {exc.strerror}"
    except UnicodeError:
        return None, "unreadable receipt"
    if p.stderr:
        sys.stderr.write(clip(p.stderr, 3000))
    try:
        target, request, reason, receipt, path = json.loads(p.stdout)
        if (target != pane or not isinstance(request, str) or not re.fullmatch(r"[0-9a-f]{32}", request)
                or not prompt.startswith(f"Request {request}. ")):
            return None, "wrong receiver or request"
        if p.returncode == ASK_EXIT["no_turn"] and not receipt and isinstance(reason, str):
            detail = f" ({path})" if path and (not pin or pin[0] != path) else ""
            return None, f"ask.py exit {p.returncode}: {reason}{detail}"
        if pin is None:
            if (p.returncode == ASK_EXIT["reply"] and reason == "accepted" and isinstance(receipt, list)
                    and len(receipt) == 3 and path == receipt[0] and os.path.isabs(path)
                    and type(receipt[1]) is int and receipt[1] > 0 and re.fullmatch(r"[0-9a-f]{64}", receipt[2])):
                return 0, receipt
        elif receipt == pin and path == pin[0]:
            if reason == "received" and p.returncode in (ASK_EXIT["reply"], ASK_EXIT["timeout"]):
                return 0, ""
            if reason == "question" and p.returncode == ASK_EXIT["blocked"]:
                return 0, "question"
    except (TypeError, ValueError, RecursionError):
        pass
    return None, f"ask.py exit {p.returncode} without a valid receipt"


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


def wait_record(space, old, pane):
    """Snapshot before retirement, while the caller still has its coordinator record. Not a claim on any task."""
    new = read_record(pane) or {}
    info = {"space": space, "old_created_ms": old.get("created_ms"), "new_created_ms": new.get("created_ms"),
            "open_waits": []}
    try:
        tasks = ledger_read(space)["tasks"]
    except LedgerError as exc:
        print(f"Warning: cannot list open waits: {exc}. The successor must check the ledger.", flush=True)
        info["wait_error"] = True
        return info
    for key, task in tasks.items():
        try:
            if (key != task.get("key") or task.get("space") != space
                    or (task.get("outcome") is not None and not isinstance(task["outcome"], dict))
                    or not isinstance(task.get("owner"), dict) or not isinstance(task.get("pane"), str)
                    or (task.get("result") is not None and not isinstance(task["result"], str))
                    or not _valid_created_ms(task.get("created_ms")) or type(task.get("deadline")) not in (int, float)
                    or type(task.get("attempt")) is not int):
                info["wait_error"] = True
                continue
            wait = handoff_wait(task)
            if wait and task_authority(task, old, allow_ended=False)[0]:
                info["open_waits"].append(wait)
        except (AttributeError, TypeError, ValueError, OSError):
            # One unreadable row must not roll back the handoff or hide the other waits.
            info["wait_error"] = True
    return info


def record_handoff(path, me, pane, name, status, cause=None, roles=None, account=None, waits=None, attempt=None,
                   commit=None, verify=None):
    """Append a row. For a transfer, publish its marker while still holding the journal lock."""
    record_file = os.path.join(os.path.dirname(path), "handoffs.jsonl")
    entry = {"time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "old_pane_id": me, "new_pane_id": pane, "new_name": name, "handoff_file": path, "status": status}
    entry["attempt"] = attempt or uuid.uuid4().hex
    if roles is not None:
        entry["roles"] = roles
    if account is not None:
        entry["account"] = account
    if status == "recorded":
        if commit:
            entry["requires_commit"] = True
        if waits:
            entry.update(waits)
        entry["recovery"] = (f"Check the commit marker before assigning work. If committed, only {pane} owns it. "
                             f"Delivery is unconfirmed at acceptance. If {me} remains open, "
                             f"inspect {pane}, this journal, remaining jobs and unanswered questions in {me} before manual close. "
                             f"A lost sender or expired watch cannot authorize closure. Never resume {me} after commit.")
    if cause:
        entry["cause"] = cause
    line = (json.dumps(entry) + "\n").encode("utf-8")
    cut_failed = None
    try:
        with open(record_file, "a+b", buffering=0) as f:
            # Each handoff of this directory appends to this journal. The exclusive lock holds from the size read to
            # the close, so a rollback cuts only this entry and no entry of another handoff.
            lock_journal(f, record_file)
            # A short write is no failure: write the rest in a loop. On a failure after a partial write, cut the file
            # back to its size before, so no partial line stays for the next append to join.
            size = os.fstat(f.fileno()).st_size
            # SIGKILL bypasses rollback. Isolate a torn tail so readers can skip just that row.
            torn = size and os.pread(f.fileno(), 1, size - 1) != b"\n"
            view = memoryview(b"\n" + line if torn else line)
            total = len(view)
            if verify:
                verify()
            try:
                while view:
                    count = f.write(view)
                    if not count:
                        raise OSError("incomplete journal append")
                    view = view[count:]
            except BaseException as exc:
                if len(view) < total:
                    try:
                        f.truncate(size)
                    except OSError as cut:
                        cut_failed = OSError(f"{exc or type(exc).__name__}; the rollback failed too ({cut}): "
                                             f"{record_file} can hold a partial line after byte {size}. "
                                             "Inspect the journal.")
                        raise cut_failed from exc
                raise
            if commit:
                os.fsync(f.fileno())
                attempts.sync_dir(os.path.dirname(record_file))
                attempts.publish(attempts.marker_path(commit), attempts.marker(commit, line), verify=verify)
    except BaseException as exc:
        if cut_failed is not None and exc is not cut_failed:
            # The close failed after the failed rollback: the partial line stays the main error.
            raise OSError(f"{cut_failed} The journal close failed too ({exc or type(exc).__name__}).") from cut_failed
        raise
    return record_file


def finish_attempt(data, status, cause=None):
    """One outcome append only. A lost acknowledgment must not cause another append or authorize cleanup."""
    new = data.get("candidate") or {}
    saved = True
    try:
        record_handoff(data["handoff_file"], data["old"]["pane"], new.get("pane"), new.get("name"), status,
                       cause=cause if status != "delivered" else None, attempt=data["attempt"])
    except (OSError, KeyboardInterrupt):
        saved = False
    try:
        attempts.save(data, "done", outcome=status, last_phase=data["phase"])
    except (OSError, KeyboardInterrupt):
        saved = False
    if not saved:
        print(f"Warning: cannot confirm the {status} outcome. Inspect --reconcile --attempt {data['attempt']}.",
              flush=True)
    return saved


def second_prompt(path, record_file, me, question=False, kept=False, notes=(), waits=None):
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
    resume = ""
    if waits and waits.get("wait_error"):
        resume = " The list of open waits may be incomplete. Check the task ledger before continuing."
    if waits and waits["open_waits"]:
        # Leave result paths in the journal. The ledger supplies them to the verified wait, not to a shell.
        watch = shlex.quote(os.path.join(HERE, "watch.py"))
        resume += (" Start each command below once in the background."
                   " Collect the ledger after each wait. Send no prompt to a task pane.\n" + "\n".join(
                       f'python3 {watch} --task {wait["key"]} --space {shlex.quote(waits["space"])} --wait-only --handoff'
                       for wait in waits["open_waits"]))
    return (f"Request {uuid.uuid4().hex}. The handoff is recorded in {record_file}. {old} "
            f"Continue the work of the handoff file {path}.{extra}{note}{resume}")


def send_second(pane, prompt, harness, sid, pin):
    """Send once. Even a timeout needs a matching transcript receipt."""
    code, detail = ask(pane, prompt, SEND_SECONDS, harness, sid, pin)
    if code != 0:
        return False, f"{detail}; acceptance transcript: {pin[0]}"
    return True, detail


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


def rollback(found, workspace, me, pane, name, started, attempt=None):
    """Close only this uncommitted candidate. A name, a stale record or a role label alone is insufficient."""
    if pane == me or not name or not workspace:
        return False

    def belongs(record):
        return (attempts.belongs(record, me, workspace, pane, name, started)
                and (not attempt or not attempt.get("candidate")
                     or record["created_at_epoch"] == attempt["candidate"]["created"]))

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
    if attempt:
        current = attempts.candidate(attempt, pane, name, term if found["backend"] == "core" else live)
        if not current or (attempt.get("candidate") and current != attempt["candidate"]):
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
    if not record_absent(me) and read_record(me) != saved:
        return False
    if found["backend"] == "core":
        if not matches_role(me, workspace, old, RETIRED_ROLE):
            return False
    else:
        try:
            verify_caller(False, me, workspace, old, saved, excluded=record_absent(me))
        except OSError:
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
    if outcome != b"D":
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
            try:
                verify_caller(False, me, workspace, old, None, excluded=True)
            except CallerGone:
                return
            except OSError as exc:
                identity_changed = True
                detail = str(exc)
                break
        if core and (live_app(term) != live_app(old) or not record_absent(me)):
            identity_changed = True
            detail = "caller app, identity or local record changed"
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
        retry_safe = (retired_label_ok and can_stop and can_stop_agent(agent, old_pid)
                      and matches_role(me, workspace, old, RETIRED_ROLE) and record_absent(me))
        did_stop = retry_safe and freeze(agent)
        if did_stop:
            stop_note = f" The agent of {me} is stopped."
        elif _valid_agent(agent) and alive(agent[0], agent[1]):
            stop_note = f" The agent of {me} was not stopped."
        watch = start_watchdog(me, workspace, old_created_ms, old_pid, agent, live_app(old)) if retry_safe else None
        if watch and not (matches_role(me, workspace, old, RETIRED_ROLE) and record_absent(me)):
            abort_watchdog(watch)
            watch = None
        if watch and release_watchdog(watch, outcome):
            retry = " A detached watchdog accepted the close retry."
        else:
            retry = f" Automatic retry unconfirmed. Inspect {me} before a manual close."
    fail(f"could not confirm closure of old pane {me}: {detail[:200]}. Only {pane} owns the work."
         f"{stop_note}{retry} Stop here.", EXIT["close_failed"])


def main():
    if "--reconcile" in sys.argv[1:]:
        args = sys.argv[1:]
        args.remove("--reconcile")
        try:
            if len(args) != 2:
                raise ValueError
            attempts.reconcile(*args)
        except attempts.BAD_DATA:
            fail("recovery unavailable; use --reconcile with --file PATH or --attempt ID. Do not retry the handoff.",
                 EXIT["usage"])
        return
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
    caller = check_caller(found)
    # A background command can outlive the caller's turn. Serialize attempts from the same pane.
    with open(record_path(caller[0]) + ".handoff-lock", "a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail(f"a handoff from {caller[0]} is already running. Do not send another prompt.", EXIT["usage"])
        if read_record(caller[0]) != caller[3]:
            fail(f"pane {caller[0]} no longer owns the work", EXIT["usage"])
        transfer(opts, found, *caller)


def table_harness(model):
    """The harness of the row of a model table name in --model, else None (an exact model ID or no table file). A table
    that is not valid exits with usage (owner_table)."""
    return model_table.harness_of(owner_table(), model) if model else None


def allowed_jobs(jobs, opts):
    """The jobs of `jobs` that the wait gate waits for: a job whose PID the owner allows (--allow-jobs) is out, and one
    line names it with the word of the owner."""
    out = [j for j in jobs if j["pid"] in opts["allow_jobs"]]
    if out:
        print("the owner allows these long commands to end with the pane (--allow-jobs): "
              + "; ".join(f"PID {j['pid']} `{j['command']}`" for j in out)
              + f". Owner word: {opts['owner_word'].strip()}", flush=True)
    return [j for j in jobs if j["pid"] not in opts["allow_jobs"]]


def restore_file(path, text):
    """Write back `text`, the handoff file of before this call: the old coordinator keeps the work, and the role models
    of the section of its own handoff file stay in force. A failed write prints a warning."""
    try:
        write_file(path, text)
    except OSError as exc:
        print(f"warning: cannot restore the text of {path} from before the handoff ({exc.strerror}). Check its section "
              f"{ROLES_SECTION!r} before the next launch.", flush=True)


def candidate_target(data, pane):
    if data["backend"] == "core":
        state, target = core_get(pane)
        return target if state == "ok" else None
    rc, result, _ = herdr("pane", "get", pane, timeout=20)
    return ((result or {}).get("result") or {}).get("pane") if not rc else None


def live_candidate(data, pane, name):
    return attempts.candidate(data, pane, name, candidate_target(data, pane))


def clear_handoff_tag(data, pane, name):
    """The successor is still waiting for work. Keep the record tagged until the core label is gone."""
    try:
        record = read_record(pane)
        target = candidate_target(data, pane)
        if (not record or record.get("handoff_attempt") != data["attempt"]
                or attempts.candidate(data, pane, name, target) != data["candidate"]
                or attempts.journal(data)[2] != "committed" or record != read_record(pane)):
            raise ValueError
        if data["backend"] == "core" and "skill.handoff" in target["labels"]:
            code, reply, _ = hc("label", pane, "skill.handoff=", timeout=20)
            if code or core_error_kind(reply):
                raise OSError
            target = candidate_target(data, pane)
            if (attempts.candidate(data, pane, name, target) != data["candidate"]
                    or "skill.handoff" in target["labels"] or read_record(pane) != record):
                raise ValueError
        del record["handoff_attempt"]
        write_record(pane, record)
    except attempts.BAD_DATA:
        warn(f"Cleanup: cannot confirm removal of the handoff tag on {pane}. "
             f"Keep the attempt and journal. Inspect --reconcile --attempt {data['attempt']}.")


def transfer(opts, found, me, workspace, own_harness, saved, old_record):
    on_core = found["backend"] == "core"
    old_pid = old_record.get("pid")
    old_created_ms = old_record.get("created_ms")
    path, text = check_file(opts["file"])
    # Each --model loads the table here, also with --harness: a table that is not valid exits with usage before a wait
    # for jobs and before the file changes (parse_roles does the same for --roles).
    row_harness = table_harness(opts["model"])
    harness = opts["harness"] or row_harness or own_harness
    if harness not in HARNESSES:
        fail(f"cannot tell the harness of pane {me} ({harness}); give --harness claude, pi or agy",
             EXIT["usage"])
    if opts["account"] and harness != "claude" and row_harness != harness:
        fail(f"--account applies only to the harness claude or to a name of the model table in --model, and pane {me} "
             f"runs {harness}; give --harness claude", EXIT["usage"])

    # On herdr-core: inspect long commands of the own agent. Unsupported shell-parent sessions, gated outputs, or
    # failed watchdog preparation fall back to the bounded pre-transfer wait gate before spawning anything.
    agent = agent_process(old_pid) if on_core and sys.platform != "darwin" else None
    can_stop = can_stop_agent(agent, old_pid) if on_core else False
    jobs = []
    if on_core:
        coverage, jobs, detail = scan_jobs(agent, old_pid, own_harness)
        if coverage in ("unknown", "unsupported"):
            if opts["allow_unknown"]:
                print(f"Warning: {detail}. The owner allows the handoff without job protection. "
                      f"Owner word: {opts['owner_word'].strip()}", flush=True)
            else:
                retry = (' Only if the owner accepts that unseen jobs can end with the pane, retry with '
                         '--allow-jobs unknown --owner-word "<the words>".' if sys.platform == "darwin" else "")
                fail(f"job scan {coverage}: {detail}. Nothing started." + retry, EXIT["jobs_running"])
        elif opts["allow_unknown"]:
            fail("--allow-jobs unknown applies only when the macOS job scan fails. Nothing started.", EXIT["usage"])
    elif opts["allow_unknown"]:
        fail("--allow-jobs unknown requires a terminal of the Herdr app.", EXIT["usage"])
    # --allow-jobs: only a command that a wait gate lists. Each job when the agent cannot stop; else each job with the
    # plan `gate`, and a job with the plan `free` (file output) only when the watchdog is not ready: a ready watchdog
    # keeps it after the handoff.
    unknown = sorted(opts["allow_jobs"] - {j["pid"] for j in jobs}) if on_core else []
    if unknown:
        fail(f"--allow-jobs names PID {', '.join(map(str, unknown))}, which the job scan does not list. Nothing "
             "started.", EXIT["usage"])
    free = [j for j in jobs if can_stop and j.get("plan") == "free"]
    gated = allowed_jobs([j for j in jobs if j not in free], opts)
    if gated:
        wait_gate(gated, opts["job_wait"])
    jobs = remaining_jobs(free)

    watch = None
    if on_core and jobs:
        watch = start_watchdog(me, workspace, old_created_ms, old_pid, agent, live_app(old_record), jobs=jobs,
                               limit=opts["job_limit"], timeout=opts["timeout"] + LAUNCH_SECONDS["core"][harness])
        protected = sorted(j["pid"] for j in jobs if j["pid"] in opts["allow_jobs"])
        if watch and protected:
            abort_watchdog(watch)
            fail(f"--allow-jobs names PID {', '.join(map(str, protected))}, which the ready watchdog keeps after the "
                 "handoff: it does not end with the pane. Run the handoff again without this PID. Nothing started.",
                 EXIT["usage"])
        if not watch:
            print(f"warning: could not prepare a ready watchdog for {len(jobs)} long command(s); "
                  "falling back to the wait gate before starting the new coordinator.", flush=True)
            gated = allowed_jobs(jobs, opts)
            if gated:
                wait_gate(gated, opts["job_wait"])
            jobs = []

    started = time.time()
    committing = False
    sid = uuid.uuid4().hex if harness == "pi" else None
    retirement_attempted = excluded = appended = False
    pane, name, code = None, None, None
    data = None
    try:
        lines = core_open_panes(workspace, me) if on_core else open_panes(workspace, me)
        data = attempts.begin(path, found["backend"], workspace, me, old_record, harness, sid, started)
        append_panes(path, text, lines, opts.get("role_models"), jobs_section(path, me, jobs, opts["job_limit"]),
                     free_review.state_on(saved, bind=False))
        appended = True
        attempts.save(data, "launch")
        print(f"attempt {data['attempt']}: launch", flush=True)
        launch_opts = dict(opts, backend=found["backend"], attempt=data["attempt"])
        pane, name, code = spawn(launch_opts, harness, start_folder(found, me), path, sid)
        if not pane and code == 124:
            record = attempts.launch_record(data)
            if record:
                pane, name = record["pane_id"], record["name"]
        if not pane:
            fail(f"launch: spawn.py exit {code} without a pane ID. Inspect panes.py before retrying; "
                 "no work prompt was sent.", EXIT["spawn_failed"])
        new = live_candidate(data, pane, name)
        if not new:
            fail(f"launch: cannot verify candidate {pane}. Inspect both panes.", EXIT["spawn_failed"])
        attempts.save(data, "candidate", candidate=new)
        print(f"candidate: {pane} {name}", flush=True)
        if code:
            reason = "startup question" if code == SPAWN_EXIT["startup_question"] else "start failed"
            fail(f"launch: spawn.py exit {code} ({reason}) for {pane} {name}",
                 EXIT["startup_question"] if code == SPAWN_EXIT["startup_question"] else EXIT["spawn_failed"])
        print(f"acceptance: waiting up to {opts['timeout']} seconds", flush=True)
        code, pin = ask(pane, start_prompt(path, me), opts["timeout"], harness, sid)
        if code != 0:
            fail(f"no fresh {MARKER} from {pane} {name} ({pin})", EXIT["not_accepted"])
        attempts.save(data, "accepted", pin=pin)
        if watch and remaining_jobs(jobs) and watch.poll() is not None:
            fail("the prepared watchdog exited before ownership transferred", EXIT["record_failed"])
        waits = wait_record(workspace, dict(old_record, address=me), pane) if on_core else None

        def verify_commit():
            # The lock can outlast a pane or its local record. Check the receiver before excluding the sender for good.
            if live_candidate(data, pane, name) != new:
                raise OSError("candidate identity changed")
            verify_caller(on_core, me, workspace, old_record, saved, retired=on_core, excluded=True)

        try:
            verify_caller(on_core, me, workspace, old_record, saved)
            if on_core:
                retirement_attempted = True
                if not set_role(me, workspace, old_record, "coordinator", RETIRED_ROLE):
                    fail(f"cannot verify retirement of {me}. Inspect both panes and the journal.", EXIT["record_failed"])
                attempts.save(data, "retired")
            attempts.save(data, "excluding")
            verify_caller(on_core, me, workspace, old_record, saved, retired=on_core)
            excluded = True
            os.unlink(record_path(me))  # Unlike best-effort cleanup, exclusion requires success.
            attempts.save(data, "excluded")
            committing = True
            record_file = record_handoff(path, me, pane, name, "recorded", roles=opts["roles"], account=opts["account"],
                                         waits=waits, attempt=data["attempt"], commit=data, verify=verify_commit)
        except OSError as exc:
            raise OSError(f"cannot complete ownership record beside {path}: {exc}") from exc
    except BaseException as exc:
        abort_watchdog(watch)
        if committing:
            # A rename, sync or journal close can raise after publication. Never undo a visible transfer.
            try:
                attempts.marker_path(data).lstat()
            except FileNotFoundError:
                state = "not committed"
            except OSError:
                state = "unknown"
            else:
                state = attempts.journal(data)[2]
            if state != "not committed":
                if state == "committed":
                    clear_handoff_tag(data, pane, name)
                finish_attempt(data, "failed", str(exc))
                owner = f"Only {pane} owns the work." if state == "committed" else "Ownership is unknown."
                fail(f"Commit error: {exc}. {owner} No work prompt or close sent. "
                     f"Inspect --reconcile --attempt {data['attempt']}.", EXIT["send_failed"])
        if data:
            finish_attempt(data, "failed", getattr(exc, "cause", None) or str(exc) or type(exc).__name__)
        closed = None
        if pane:
            closed = rollback(found, workspace, me, pane, name, started, data)
            if not closed:
                candidate = f"{pane} ({name})" if name else pane
                print(f"Warning: cannot verify rollback. Candidate {candidate} may still be open. "
                      f"Inspect it, pane {me} and the journal. Do not retry.", flush=True)
            else:
                if retirement_attempted and not excluded:
                    # The core may have applied the label before a timeout. Check before reporting recovery.
                    excluded = not read_record(me) or not matches_role(me, workspace, old_record, "coordinator")
                if excluded and not restore_previous(found, me, workspace, old_record, saved):
                    print(f"Candidate closed; cannot confirm restoration of {me}. Inspect its record and label.", flush=True)
                else:
                    print(f"Rolled back candidate {pane}. Check {me} before continuing.", flush=True)
        if appended and (not pane or closed):
            restore_file(path, text)  # no new coordinator: the old one keeps the work and its role models
        if isinstance(exc, OSError):
            fail(str(exc), EXIT["record_failed"])
        raise

    # The marker now assigns the work to the new pane. No outcome of the second send returns it to the caller.
    clear_handoff_tag(data, pane, name)
    outcome = None
    status = "failed"
    why = None
    kept = False
    notes = []
    question = False
    try:
        attempts.save(data, "recorded")
        if on_core:
            move_coordinator_links([me], pane)
            question, recovery = capture_question(me, path, old_record, workspace)
            if recovery:
                notes.append(recovery)
            jobs = remaining_jobs(jobs)
            if jobs and not notes:
                kept = (watch is not None and watch.poll() is None and can_stop
                        and matches_role(me, workspace, old_record, RETIRED_ROLE) and record_absent(me) and freeze(agent)
                        and watch.poll() is None)
                if not kept:
                    notes.append(f"Job protection unconfirmed in {me}; inspect listed jobs and outputs before manual close")
            refresh_handoff_jobs(path, me, jobs, opts["job_limit"])
        prompt = second_prompt(path, record_file, me, question=question, kept=kept, notes=notes, waits=waits)
        attempts.save(data, "sending", kept=kept, work_digest=hashlib.sha256(prompt.encode()).hexdigest())
        status = "unknown"
        ok, why = send_second(pane, prompt, harness, sid, pin)
        status = "delivered" if ok else "unknown"
        attempts.save(data, "sent")
        if not ok:
            fail(f"work delivery unconfirmed: {why}; only {pane} owns the work. Inspect it before sending any input.",
                 EXIT["delivery_unconfirmed"])
        outcome = b"D"
        question_note = " The new coordinator waits on a question or an approval." if why else ""
        print(f"work delivered: new pane {pane} {name}, record {record_file}.{question_note}", flush=True)
    except OSError as exc:
        why = why or str(exc)
        failure = {"unknown": "delivery_unconfirmed", "delivered": "close_failed", "failed": "send_failed"}
        fail(f"Cannot complete delivery record during handoff to {pane}: {exc}", EXIT[failure[status]])
    except BaseException as exc:
        why = why or str(exc) or type(exc).__name__
        raise
    finally:
        if not finish_attempt(data, status, why):
            outcome = None
        if outcome is None or not kept:
            abort_watchdog(watch)
        if outcome is None:
            print(f"No close authorized for {me}. Use --reconcile --attempt {data['attempt']}. "
                  f"Inspect {pane} and {record_file}; never repeat an uncertain send. "
                  f"Only {pane} owns the work.", flush=True)

    if outcome is None:
        fail("Delivery succeeded but the outcome write is unconfirmed. Inspect the journal.", EXIT["close_failed"])
    try:
        verify_caller(on_core, me, workspace, old_record, saved, retired=on_core, excluded=True)
    except CallerGone:
        abort_watchdog(watch)
        if not notes:
            return
    except OSError as exc:
        abort_watchdog(watch)
        fail(f"{exc}. No close sent. Only {pane} owns the work.", EXIT["close_failed"])
    else:
        if kept and not release_watchdog(watch, outcome):
            notes.append(f"Automatic close unconfirmed for {me}; inspect its jobs before manual close")
    if notes:
        print(f"Cleanup: {'; '.join(notes)}. Inspect {pane} and {record_file}.", flush=True)
        sys.exit(EXIT["close_failed"])
    if not kept:
        close_previous(dict(found, record=old_record), me, workspace, pane, agent, can_stop=can_stop,
                       retired_label_ok=on_core, outcome=outcome)


if __name__ == "__main__":
    main()

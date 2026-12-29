#!/usr/bin/env python3
"""Hand the work of this coordinator pane to a new coordinator, then close this pane.

Usage: handoff.py --file <handoff.md> [--harness claude|pi|agy] [--account 1|2|3] [--model NAME] [--thinking LEVEL]
                  [--timeout SECONDS] [--roles ROLE:HARNESS:MODEL[:THINKING],...] [--job-wait SECONDS]
                  [--job-limit SECONDS] [--allow-jobs PID[,PID...]] [--owner-word TEXT] [--target-word TEXT]
       handoff.py --check-caller
       handoff.py --reconcile (--file <handoff.md> | --attempt <id>)
       handoff.py --adopt --attempt <id>

1. Checks: inside Herdr, this pane is a coordinator (a record of init.py or spawn.py), and the
   handoff file exists and is not empty. A bad --roles or --account value fails first: each role of --roles must read
   back from its line of the section below with the same harness, account, model and level (a model ID with a colon:
   give its name of the model table). A model table that is not valid fails too, and so does a name of the model table
   whose row has a harness that this kit edition does not start. A harness that this kit edition does not start
   (_common.EDITION_HARNESSES; the core edition starts pi only) fails in --harness, in --roles and as the harness of
   the new coordinator, and so does --account there. A claude target fails
   when Claude Code does not trust the start folder (check_target_trust). A failed check starts
   nothing. --account applies only when the harness of the new coordinator is claude, or to a model table name.
2. Appends the open task panes of the workspace to the handoff file. A rerun replaces that section.
   With --roles (the Role models choices of the owner, from role_set.py) it also writes the section
   "## Role models of the owner": the spawn.py inputs of each role. The harness field claude1, claude2 or claude3 gives
   `--harness claude --account 1`, `2` or `3` there. The roles reviewer2 to reviewer4 are the reviewer slots 2 to 4
   (the reviewer is slot 1); the section carries them, and the new coordinator gets them in force. Without --roles
   it removes that section, except the line `coordinator` (owner_target). While the free review of this coordinator is
   on (free_review.py), it writes the section "## Free review" with `State: on.`; spawn.py puts that state into the record of the new coordinator. Else it
   removes that section, so a copied handoff file cannot turn the free review on.
3. Starts the new coordinator with spawn.py --role coordinator (model and thinking: the request,
   else models.json, as spawn.py resolves them). The harness defaults to the harness of the row when --model is a
   name of the model table (SPAWN.md, "Model table"), else to the harness of this pane.
   The coordinator choice of the owner in force (the newest role models source that names the coordinator, with the
   sources of spawn.py) comes before models.json and before the harness of this pane. A target with another launch
   exits with usage before any change, unless --owner-word gives the words of the owner for it. With --allow-jobs,
   --owner-word counts only for the jobs, and --target-word gives the words for the target. The section carries the
   choice to the new coordinator: the target of a call with such words, else the choice in force, else no line. It
   holds only values of the call or of the older choice, never a model or a level of models.json (owner_target).
   The check runs again after the waits for jobs, directly before the first write.
   Claude: --account 1, 2 or 3 goes to spawn.py, which starts the program claude1, claude2 or claude3 in place of
   claude. Another harness takes --account only with a name of the model table in --model (one harness has it):
   --account then selects that account of its row.
   The new coordinator starts in the start folder of this pane, not in the last `cd` of its shell tool
   (start_folder).
4. The new pane reads the handoff but waits for a separate work prompt. Before the accepted reply is
   committed, a failure rolls back only this invocation's new coordinator. A failed rollback needs owner review.
   When no new coordinator stays, the handoff file gets its text of before the call again (its role models).
5. Publishing the marker after syncing acceptance transfers ownership. Send work once, and one more time only after
   ask.py proves that a local command of Claude Code took the first send. Close on a transcript receipt.
   After an unknown send, only the verified successor may adopt the work and request checked closure.
   Right after the commit, the open goal of the owner for the space goes to the new coordinator (goal_carry.py), with
   its first start time, and the work prompt names it. A goal that cannot be read gives one warning line.

An open wait of the task ledger, its own polls, and each shell, script, delegate.py or starter (timeout, env, nohup,
nice, setsid) above it that started it are no jobs: the new coordinator takes the wait. On Linux a shell or starter
counts only while it waits for its children (the wait or a skipped filter) and has no work after them; on macOS a shell
counts only when its command line runs the wait alone. A numeric tail or cut filter counts only on Linux, on the output
pipe of the wait, below such a shell, and when no other process and no shell above the wait holds a write end of its
pipe. Each other child of a wait is a job. On Linux, a long command in a session of its own goes on without the pane
when its standard input, output and error need nothing that dies with the pane (the agent, the session of the terminal, a tool server). The handoff
file names it, the handoff stops the terminal-root agent after the commit, and a child of this handoff closes the
verified retired terminal at job end or --job-limit seconds (default 3) after the delivery result.
Each other command uses the bounded wait before spawn. With no job the running agent can run its exit hooks.
A verified stdio tool server of Pi, Claude Code or agy and its descendants are not jobs, even in separate sessions.
On macOS each other possible job waits before spawn. Only after a failed scan and with the owner's permission, retry
with --allow-jobs unknown --owner-word TEXT. This does not allow a job that a successful scan finds.
--allow-jobs with --owner-word lets the named commands of the refusal end with the pane, on the word of the owner. A PID
that the wait gate would not refuse (not scanned, or a command that goes on without the pane) exits with usage.

Exit codes: see the `handoff` entry of contract.json.
"""
import sys

if "--reconcile" in sys.argv:
    sys.dont_write_bytecode = True

from contextlib import contextmanager, nullcontext, redirect_stderr
import copy
import datetime
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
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
                     exit_codes, hc, hc_command, herdr, herdr_app_pane, is_retired, live_agents, move_coordinator_links,
                     _mac_process, absent_pid, parent_pid, read_record, record_path, remove_record,
                     require_backend, require_handoff_ready, retired_path, tabs, warn, write_record, LedgerError,
                     TASK_FILES, handoff_wait, ledger_locked, ledger_read, task_authority, with_agent_pid)
import _common  # noqa: E402
__doc__ = _common.edition_doc(__doc__)
import free_review  # noqa: E402
import goal_carry  # noqa: E402
import handoff_attempt as attempts  # noqa: E402
import handoff_text  # noqa: E402
import model_table  # noqa: E402

EXIT = exit_codes("handoff")
SPAWN_EXIT = exit_codes("spawn")
MARKER = CONTRACT["handoff"]["accepted_marker"]
ASK_EXIT = exit_codes("ask")
NOT_DELIVERED = CONTRACT["ask"]["exit"]["no_turn"]["handoff_not_delivered"]
NOT_TYPED = CONTRACT["ask"]["exit"]["no_turn"]["handoff_not_typed"]
NOT_STARTED = "ask.py did not start"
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
                          COORDINATOR_LINE, QUESTION_SECTION, QUESTION_TEXT, ROLES_INTRO, ROLES_OUTRO, SCOUT_LINE, SLOTS_LINE, job_line,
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
SEND_WAIT = 60
CLOSE_SECONDS = 180
BEFORE_LABEL, BEFORE_MAX = "skill.before", 20  # the coordinators before a coordinator, newest first (LAYOUT.md)
BEFORE_SECONDS = 5  # for each of its two hc calls: the owner waits for the handoff
# watch.py --collect names a missing proof of the removal of the old pane this long after the delivery (and after the
# --job-limit of listed work), in seconds.
CLEANUP_CHECK = 30
ROLLBACK_SECONDS, ROLLBACK_POLL = 10, 0.2
# The defaults of --job-wait (the wait gate) and --job-limit (the watchdog), in seconds.
JOB_WAIT = 10
JOB_LIMIT = 3  # Work in a session of its own goes on after the close. Work in the terminal session passes the gate.
# The watchdog checks the commands this often; after a failed close it tries again this often and this many times.
JOB_POLL = 5
CLOSE_TRIES, CLOSE_PAUSE = 5, 30
WATCHDOG_READY_SECONDS = 30  # includes a core_get call (20 seconds)
# A handoff waits this long for the lock of the journal handoffs.jsonl, then records a failure.
JOURNAL_WAIT, JOURNAL_POLL = 5, 0.05
MAX_STANDBY = 86400
WATCHDOG_FLAG = "--watchdog"


def fail(msg, code):
    print(f"handoff failed: {msg}", flush=True)
    error = SystemExit(code)
    error.cause = msg
    raise error


def parse(argv):
    opts = {"file": None, "harness": None, "account": None, "model": None, "thinking": None, "timeout": "900",
            "roles": None, "job_wait": str(JOB_WAIT), "job_limit": str(JOB_LIMIT), "allow_jobs": None,
            "owner_word": None, "target_word": None}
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
        fail(f"--harness must be one of {', '.join(_common.EDITION_HARNESSES)}", EXIT["usage"])
    if opts["harness"] and opts["harness"] not in _common.EDITION_HARNESSES:
        fail(f"--harness {opts['harness']} is not part of this kit edition; it starts: "
             f"{', '.join(_common.EDITION_HARNESSES)}. Nothing started.", EXIT["usage"])
    if opts["account"] is not None:
        # Without the harness claude (the core edition), an account is only the account of a row of the model table.
        if "claude" not in _common.EDITION_HARNESSES and not table_harness(opts["model"]):
            fail(f"--account {opts['account']} applies only to a name of the model table in --model: the harness "
                 f"claude is not part of this kit edition; it starts: {', '.join(_common.EDITION_HARNESSES)}. "
                 "Nothing started.", EXIT["usage"])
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
    if opts["target_word"] is None and allowed is None:
        opts["target_word"] = opts["owner_word"]  # with --allow-jobs, --owner-word counts only for the jobs
    elif opts["target_word"] is not None and not opts["target_word"].strip():
        fail("--target-word needs the words of the owner that choose the target", EXIT["usage"])
    opts["allow_unknown"] = sys.platform == "darwin" and allowed == "unknown"
    if allowed is not None or opts["owner_word"] is not None:
        if opts["allow_unknown"]:
            allowed = None
        elif allowed is not None and not re.fullmatch(r"[1-9][0-9]{0,9}(,[1-9][0-9]{0,9})*", allowed):
            fail("--allow-jobs takes the PIDs of the refusal, joined by commas, with --owner-word", EXIT["usage"])
        if not (opts["owner_word"] or "").strip():
            fail("--owner-word needs the words of the owner, and --allow-jobs needs --owner-word", EXIT["usage"])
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
            claude = "claude" in _common.EDITION_HARNESSES
            fail(f"bad --roles part {part!r}: the harness must be one of "
                 f"{', '.join(_common.EDITION_HARNESSES + (tuple(ROLES_ACCOUNTS) if claude else ()))}"
                 + ("; an account applies only to claude" if claude else ""), EXIT["usage"])
        if harness not in _common.EDITION_HARNESSES:
            fail(f"bad --roles part {part!r}: the harness {harness} is not part of this kit edition; it starts: "
                 f"{', '.join(_common.EDITION_HARNESSES)}", EXIT["usage"])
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
    the table is ambiguous, and exits too. So does a table name of a row whose harness this kit edition does not start
    (_common.EDITION_HARNESSES): the new coordinator could not start it."""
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
        if want.get("table") and want["harness"] not in _common.EDITION_HARNESSES:
            fail(f"bad --roles part {part!r}: the model table name {model} is a model of the harness "
                 f"{want['harness']}, which is not part of this kit edition; it starts: "
                 f"{', '.join(_common.EDITION_HARNESSES)}", EXIT["usage"])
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
    """Only verified absence or the end of the same terminal counts as success during closure."""
    state = "removed"


def legacy_caller(me, workspace):
    """Herdr 1 has a tab label rather than a terminal role. Some versions omit the tab."""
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
    info = with_agent_pid(info)
    if not info["pid"]:
        raise OSError("caller agent process cannot be identified")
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
        if state == "not_found":
            raise CallerGone("caller terminal is gone")
        if state == "ok" and live.get("state") == "finished" and verify_old_terminal(
                live, me, workspace, old.get("pid"), old.get("created_ms"), (RETIRED_ROLE if retired else "coordinator",)):
            ended = CallerGone("caller terminal finished")
            ended.state = "finished"
            raise ended
        if state != "ok" or live.get("state") != "live":
            raise OSError("caller terminal is not live or cannot be checked")
        labels = live.get("labels") or {}
        facts = {"address": (live.get("address"), me), "space": (labels.get("herdr.space"), workspace),
                 "role": (labels.get("skill.role"), RETIRED_ROLE if retired else "coordinator"),
                 "app": (live_app(live), live_app(old))}
    else:
        live = legacy_caller(me, workspace)
        facts = {key: (live.get(key), old.get(key)) for key in ("agent", "tab", "label", "start")}
    for key in ("created_ms", "pid"):
        facts[key] = live.get(key), old.get(key)
    for key, (now, before) in facts.items():
        if now != before:
            raise OSError(f"caller {key} changed")
    record_ok = record_absent(me) if excluded else read_record(me) == saved
    if not record_ok:
        raise OSError("caller record changed")
    return live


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
    if "coordinator" in roles:
        lines.append(COORDINATOR_LINE)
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
            raw = f.read()
            return list(map(os.fsdecode, raw[:-1].split(b"\0"))) if raw.endswith(b"\0") else []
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


def fd_flags(pid, fd):
    with open(f"/proc/{pid}/fdinfo/{fd}", "rb") as f:
        for line in f:
            if line.startswith(b"flags:"):
                return int(line.split()[1], 8)
    raise ValueError("no descriptor flags")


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
        if not fd_flags(pid, fd) & os.O_CLOEXEC:
            return None
    reader = private_reader(pid, streams)
    if reader and {f"socket:[{peer}]" for _, peer in links.values()} <= held():
        return links, reader
    return None


def stdio_server_of(owner, pid):
    """Check the live channels, not the launch. Ordinary commands can have the same channels."""
    def held():
        try:
            return {fd_target(owner, fd) for fd in os.listdir(f"/proc/{owner}/fd")}
        except OSError:
            return set()

    streams = [fd_target(pid, n) for n in (0, 1)]
    if len(set(streams)) == 2 and all(re.fullmatch(r"pipe:\[[0-9]+\]", s or "") for s in streams):
        # agy uses pipes. A copy of the same end is not a peer.
        def pipes():
            ends = {(fd_target(owner, fd), fd) for fd in os.listdir(f"/proc/{owner}/fd") if int(fd) > 2}
            return {(s, fd_flags(owner, fd) & os.O_ACCMODE) for s, fd in ends if s in streams}
        try:
            peers = {(streams[0], os.O_WRONLY), (streams[1], os.O_RDONLY)}
            return (peers <= pipes() and fd_flags(pid, 0) & os.O_ACCMODE == os.O_RDONLY
                    and fd_flags(pid, 1) & os.O_ACCMODE == os.O_WRONLY
                    and streams == [fd_target(pid, n) for n in (0, 1)] and peers <= pipes())
        except (OSError, ValueError, IndexError):
            return False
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


def linux_launch(pid):
    argv = tuple(proc_argv(pid))
    path = proc_exe(pid)
    return (path, argv) if path and argv else None


def runs_skill_script(pid, argv=None):
    """Only the script position of an interpreter launch can identify a wait."""
    if argv is None:
        argv = proc_argv(pid)
    if len(argv) < 2 or not os.path.isabs(argv[1]):
        return None
    folder, script = os.path.split(os.path.realpath(argv[1]))
    return script if folder == os.path.realpath(HERE) else None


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


def held_streams(pids):
    """The pipes and sockets on each descriptor of the processes `pids`. None when a live one cannot be read."""
    held = set()
    for pid in pids:
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except FileNotFoundError:
            continue  # It ended: it holds nothing.
        except OSError:
            return None
        for fd in fds:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
            except FileNotFoundError:
                continue
            except OSError:
                return None
            if re.fullmatch(r"(?:pipe|socket):\[[0-9]+\]", target):
                held.add(target)
    return held


def output_plan(agent, pid, dying):
    """`free` when standard input, output and error of `pid` need nothing that dies with the pane: each is /dev/null,
    an existing regular file, or a pipe or a socket of which no process of `dying` (held_streams) holds an end.
    Descriptors above 2 do not count: the background shell of Claude Code holds a private socket there."""
    if dying is None or not _valid_agent(agent) or not alive(*agent):
        return "gate"
    for fd in (0, 1, 2):
        target = fd_target(pid, fd) or ""
        if re.fullmatch(r"pipe:\[[0-9]+\]", target):
            if target in dying:
                return "gate"
            continue
        if re.fullmatch(r"socket:\[[0-9]+\]", target):
            peer = unix_peer(int(target[8:-1]))
            if not peer or {target, f"socket:[{peer}]"} & dying:
                return "gate"
            continue
        if not os.path.isabs(target):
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


class UnstableHelpers(ValueError):
    """A process changed while the scan was checking which subtrees it could skip."""


def long_commands(agent, me=None, authority=None):
    """Check visible jobs under the Linux agent. A session boundary alone neither proves nor rules out work."""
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

    # Exclude the driver and its ancestors, not another child of a shell that runs the driver.
    chain = set()
    while me in table and me != agent[0] and me not in chain:
        chain.add(me)
        me = table[me][1]
    if me != agent[0]:  # Adoption runs in the successor, outside this tree.
        chain.clear()

    harness = proc_comm(agent[0])
    commands = linux_server_commands(harness) if harness in HARNESSES else set()
    agent_exe = proc_exe(agent[0])
    sid = table[agent[0]][3]
    candidates, tools = [], set()
    todo = list(kids.get(agent[0], []))
    while todo:
        pid = todo.pop()
        if pid == agent[0]:
            raise ValueError("cycle in the agent process list")
        todo.extend(kids.get(pid, []))
        state, parent, _, own, _ = table[pid]
        if state in ("Z", "X") or pid in chain:
            continue
        candidates.append(pid)
        if parent in tools:
            tools.add(pid)
        elif parent == agent[0] and commands and own in (sid, pid):
            if proc_comm(pid) == "exe" and agent_exe and proc_exe(pid) == agent_exe:
                continue  # A sandbox of the harness can run commands.
            launch = linux_launch(pid)
            if (server_launch(launch, commands) and stdio_server_of(agent[0], pid)
                    and linux_launch(pid) == launch):
                tools.add(pid)

    parents = {pid: table[pid][1] for pid in candidates}
    waits = task_waits([p for p in candidates if p not in tools], parents, linux_launch, os.path.realpath(sys.executable),
                       holders=[agent[0], *candidates, *chain], waiting=linux_waiting, authority=authority)
    helpers = tools | waits
    # A moved child or a reused PID anywhere in a skipped tree invalidates the exemption.
    if (any((proc_stat(p) or ())[1:] != table[p][1:] for p in helpers)
            or (proc_stat(agent[0]) or ())[3:] != table[agent[0]][3:] or proc_comm(agent[0]) != harness):
        raise UnstableHelpers("a helper or the terminal agent changed during the job scan")

    # What dies with the pane: the agent, each process of the session of the terminal and each verified tool server.
    dying = held_streams([agent[0], *tools, *(p for p, st in table.items() if st[3] == sid and st[0] not in ("Z", "X"))])
    jobs = []
    for pid in candidates:
        if pid in helpers:
            continue
        start = table[pid][4]
        # Work in the session of the terminal dies with it, also with its output in a file. An unreadable launch or an
        # unverified task operation (e.g. a send without a receipt) stays in the gate too.
        launch = linux_launch(pid)
        task = launch and runs_skill_script(pid, launch[1]) in ("watch.py", "delegate.py", "ask.py", "spawn.py")
        plan = "gate" if table[pid][3] == sid or not launch or task else output_plan(agent, pid, dying)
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
    """Literal, enabled stdio launches in the harness user file, shared with Linux. Never trust project entries."""
    if harness == "pi":
        profile = os.environ.get("PI_CODING_AGENT_DIR") or os.path.expanduser("~/.pi/agent")
        path = os.path.join(profile, "mcp.json")
    elif harness == "agy":
        path = os.path.expanduser("~/.gemini/config/mcp_config.json")
    else:
        profile = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
        path = os.path.join(profile, ".claude.json")
    return stdio_commands(user_object(path).get("mcpServers"))


def user_object(path):
    """Read only a user configuration file. An unreadable or malformed file proves nothing."""
    try:
        if os.path.isabs(path) and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def stdio_commands(entries):
    if not isinstance(entries, dict):
        return set()
    commands = set()
    for entry in entries.values():
        if (not isinstance(entry, dict) or entry.get("enabled", True) is not True
                or entry.get("disabled", False) is not False or entry.get("type", "stdio") != "stdio"):
            continue
        command, args = entry.get("command"), entry.get("args", [])
        if (isinstance(command, str) and command and "\0" not in command and isinstance(args, list)
                and all(isinstance(arg, str) and "\0" not in arg for arg in args)):
            commands.add((command, *args))
    return commands


def local_plugin_source(market, name):
    """A directory marketplace can launch its registered source instead of the installed copy."""
    if (not isinstance(market, dict) or not isinstance(market.get("source"), dict)
            or market["source"].get("source") != "directory" or not isinstance(market.get("installLocation"), str)):
        return None
    location = Path(market["installLocation"])
    plugins = user_object(location / ".claude-plugin/marketplace.json").get("plugins")
    if isinstance(plugins, list):
        for plugin in plugins:
            if isinstance(plugin, dict) and plugin.get("name") == name:
                folder = plugin.get("source")
                if isinstance(folder, str) and folder.startswith("./") and ".." not in Path(folder).parts:
                    return str(location / folder)
    return None


def claude_plugin_commands():
    """Use only the manifests of enabled user installations, not a project's plugins."""
    profile = Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
    enabled = user_object(profile / "settings.json").get("enabledPlugins")
    installed = user_object(profile / "plugins/installed_plugins.json").get("plugins")
    markets = user_object(profile / "plugins/known_marketplaces.json")
    if not isinstance(enabled, dict) or not isinstance(installed, dict):
        return set()
    commands = set()
    for key, records in installed.items():
        if enabled.get(key) is not True or not isinstance(records, list):
            continue
        name, _, market = key.partition("@")
        for record in records:
            if not isinstance(record, dict) or record.get("scope") != "user":
                continue
            root = record.get("installPath")
            if not isinstance(root, str) or not os.path.isabs(root):
                continue
            manifest = user_object(Path(root) / ".claude-plugin/plugin.json")
            if manifest.get("name") != name:
                continue
            entries = manifest.get("mcpServers")
            if entries == "./.mcp.json":
                config = user_object(Path(root) / ".mcp.json")
                entries = config.get("mcpServers", config)
            source = local_plugin_source(markets.get(market), name)
            for command in stdio_commands(entries):
                for directory in (root, source) if source else (root,):
                    commands.add(tuple(arg.replace("${CLAUDE_PLUGIN_ROOT}", directory) for arg in command))
                # This launcher execs a versioned binary in the plugin cache, including a previous version
                # while it downloads an update. Match only its fixed MCP invocation, never a name alone.
                if (key == "computer-use-linux@computer-use-linux"
                        and command == ("${CLAUDE_PLUGIN_ROOT}/bin/computer-use-linux", "mcp")):
                    cache = Path(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"))
                    for binary in (cache / "computer-use-linux/plugin").glob("v*/computer-use-linux"):
                        if re.fullmatch(r"v\d+\.\d+\.\d+", binary.parent.name):
                            commands.add((str(binary), "mcp"))
    return commands


def linux_server_commands(harness):
    commands = mac_server_commands(harness)
    if harness == "claude":
        commands.update(claude_plugin_commands())
    # The kit launcher validates the pinned proxy, then execs uvx with the remaining arguments unchanged.
    for command, *args in list(commands):
        if (os.path.basename(command) == "python3" and len(args) >= 2 and os.path.isabs(args[0])
                and os.path.basename(args[0]) == "kit_aws_proxy.py"
                and re.fullmatch(r"mcp-proxy-for-aws-cli==\d+\.\d+\.\d+", args[1])):
            commands.add(("uvx", *args[1:]))
    return commands


def mac_server_launch(pid, commands):
    return server_launch(mac_launch(pid), commands, mac=True)


def server_launch(launch, commands, *, mac=False):
    """Match an executable and its full argument list. Do not print arguments: they can hold secrets."""
    if not launch:
        return False
    path, argv = launch
    for command, *args in commands:
        program = shutil.which(command)
        if not program or not os.path.isabs(program):
            continue
        # uvx can replace itself with the uv binary beside it. Keep every configured argument.
        if os.path.basename(program) == "uvx":
            uv = os.path.join(os.path.dirname(program), "uv")
            if path == os.path.realpath(uv) and argv == (uv, "tool", "uvx", *args):
                return True
        if argv[0] in (command, program) and argv[1:] == tuple(args):
            # The system /bin/sh dispatches to bash on macOS.
            if path == os.path.realpath(program) or (mac and program == "/bin/sh" and path == "/bin/bash"):
                return True
        # An interpreter can prefix the script path.
        if (len(argv) == len(args) + 2 and argv[1] == program and argv[2:] == tuple(args)
                and os.path.basename(path) in ("node", "python3", "bash", "sh", "zsh")
                and path == os.path.realpath(shutil.which(argv[0]) or "")):
            return True
        # npx replaces argv with its npm exec title. macOS keeps argc; Linux exposes zero padding instead.
        # Require a full, unambiguous match to the configured words. Other npm options stay jobs.
        if (os.path.basename(program) == "npx" and path == os.path.realpath(shutil.which("node") or "")
                and (len(argv) == len(args) + 2 if mac else len(argv) > 1) and not any(argv[1:])):
            words = args[1:] if args and args[0] in ("-y", "--yes") else args
            if (words and not words[0].startswith("-") and all(re.fullmatch(r"[\w@./:=-]+", w) for w in words)
                    and argv[0] == "npm exec " + " ".join(words)):
                return True
    return False


def mac_links(processes):
    """One bounded lsof read. Match reciprocal device and peer fields, not path names or FD numbers."""
    pids = ",".join(map(str, processes))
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
    return links


def mac_channels(agent, candidates):
    links = mac_links([agent, *candidates])
    held = {(kind, peer, local) for fd, (kind, local, peer) in links.get(agent, {}).items() if fd > 2}
    channels = {}
    for pid in candidates:
        streams = tuple(links.get(pid, {}).get(fd) for fd in (0, 1))
        if all(s in held for s in streams) and len({end for s in streams for end in s[1:]}) == 4:
            channels[pid] = streams
    return channels


def open_task_wait(argv, ledgers=None, sent=False, authority=None):
    """The task pane of a live ledger wait, else False. Only such a wait can pass to the successor. A missing or malformed
    row is not proof. `sent`: the send
    step of delegate.py (its ask.py child) passes only after ask.py wrote its send receipt into the row: before it the
    send can still run, and a close cuts it. `authority`: (space, old), the space and the record of the old coordinator
    with its address. The wait passes only with the authority that wait_record requires (task_authority without an
    ended owner): an unassigned wait, or one of another owner, stays a job. None passes no wait."""
    try:
        if not authority or argv.count("--space") != 1 or argv[argv.index("--space") + 1] != authority[0]:
            return False
        if argv.count("--task") != 1 or argv.count("--space") != 1:
            return False
        key = argv[argv.index("--task") + 1]
        space = argv[argv.index("--space") + 1]
        if ledgers is None:
            ledgers = {}
        if space not in ledgers:  # One snapshot per space for this scan only.
            ledgers[space] = ledger_read(space)["tasks"]
        row = ledgers[space].get(key)
        if not row or row.get("key") != key or row.get("space") != space:
            return False
        if "--pane" in argv and (argv[argv.index("--pane") + 1] != row.get("pane")
                                 or argv[argv.index("--file") + 1] != row.get("result")):
            return False
        if not argv[0].startswith("--") and argv[0] != row.get("pane"):  # delegate.py's ask.py child
            return False
        return (type(row.get("attempt")) is int
                and ((row.get("send") == "none" and not sent)
                     or (row.get("send") == "sent" and type(row.get("sent_turn")) is int))
                and handoff_wait(row) is not None
                and isinstance(row.get("owner"), dict) and task_authority(row, authority[1], allow_ended=False)[0]
                and shown_row(key, row) and wait_files(row.get("files")) and row["pane"])
    except (IndexError, KeyError, AttributeError, TypeError, ValueError, OverflowError, OSError):
        return False


def follow_panes(argv, ledgers, authority):
    """The terminals that `watch.py --follow` reads (each task pane and owner of the ledger), else None. That wait holds
    no task and writes nothing, so its end loses nothing: it needs no row. Only its two exact forms count."""
    if not authority or not (argv == ("--follow",) or len(argv) == 3 and argv[:2] == ("--follow", "--seen")):
        return None
    space, old = authority
    try:
        if space not in ledgers:
            ledgers[space] = ledger_read(space)["tasks"]
        return frozenset([old.get("address")] + [
            name for row in ledgers[space].values() for name in (row.get("pane"), (row.get("owner") or {}).get("address"))
            if isinstance(name, str)])
    except (AttributeError, TypeError, OSError):
        return None


def mac_task_waits(candidates, table, holders=(), polls=None, authority=None):
    interpreter = mac_launch(os.getpid())  # Python can run from a framework, not sys.executable.
    if not interpreter:
        return set()
    return task_waits(candidates, {p: table[p][0] for p in candidates}, mac_launch, interpreter[0], mac=True,
                      holders=holders, polls=polls, authority=authority)


def pipe_writers(stream, pids):
    """The processes of `pids` that hold a write end of the Linux pipe `stream` (pipe:[inode]) on any descriptor. None
    when a live one cannot be read."""
    held = set()
    for pid in pids:
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except FileNotFoundError:
            continue  # It ended: it holds nothing.
        except OSError:
            return None
        for fd in fds:
            try:
                if (os.readlink(f"/proc/{pid}/fd/{fd}") == stream
                        and fd_flags(pid, fd) & os.O_ACCMODE != os.O_RDONLY):
                    held.add(pid)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return None
    return held


def wait_filters(origins, allowed, filters, holders, mac=False):
    """Follow only verified pipe edges from the standard output of each verified wait itself into numeric display
    filters. A consumer passes only when no process of `holders` outside `allowed` (the waits and the wrappers that
    wait for them) and the filters found holds a write end of its input: a pipe that also carries other work, or a
    holder that cannot be read, keeps it a job. A consumer can itself be a real job.

    An edge joins the standard output of one process to the standard input of the next one: on macOS the reciprocal
    lsof addresses of the two ends, on Linux the inode that both ends name."""
    if not origins or not filters:
        return set()
    others = set(holders) - set(allowed)
    links = mac_links(sorted({*origins, *filters, *others})) if mac else {}

    def pipe(pid, fd):
        if not mac:
            target = fd_target(pid, fd)
            return target if target and re.fullmatch(r"pipe:\[[0-9]+\]", target) else None
        link = links.get(pid, {}).get(fd)
        if link and link[0] == b"PIPE":
            return link[1:] if fd else (link[2], link[1])
        return None

    def writers(stream, pids):
        if not mac:
            return pipe_writers(stream, pids)
        return {pid for pid in pids for kind, *ends in links.get(pid, {}).values()
                if kind == b"PIPE" and tuple(ends) == stream}

    readers = {}
    for pid in filters:
        readers.setdefault(pipe(pid, 0), []).append(pid)
    readers.pop(None, None)
    found, todo = set(), list(origins)
    while todo:
        stream = pipe(todo.pop(), 1)
        if stream not in readers:
            continue
        if writers(stream, (others | set(filters)) - found) != set():  # None (unreadable) or another writer
            continue
        children = readers.pop(stream)
        found.update(children)
        todo.extend(children)
    return found


# The real programs that only start another one: a shell, or a starter. A program that can do work of its own, for
# example python, node or make, stays a job. A starter has no work of its own; a shell can run builtins.
WAIT_STARTERS = {"timeout", "env", "nohup", "nice", "setsid"}
WAIT_WRAPPERS = {"sh", "bash", "zsh", "dash", "ksh", "fish"} | WAIT_STARTERS
# Where a process waits for a child: wait4 or waitid (do_wait), or sigsuspend until SIGCHLD (GNU timeout, zsh).
WAIT_CHANNELS = ("do_wait", "sigsuspend")


def system_program(path, argv, names):
    """True when the process (path, argv) is the system program /usr/bin/<name> for its called name, one of `names`.
    A base name alone proves nothing: another program can have it. The system can keep the program behind a link
    (uutils coreutils on Ubuntu), so the real paths count. One binary can serve many names (coreutils, busybox) and
    chooses the program by its called name, so that name counts too."""
    name = os.path.basename(argv[0]) if argv else ""
    return name in names and path == os.path.realpath("/usr/bin/" + name)


# The words between a starter and the command that it starts, each with a `\0` after it: the options with no value, the
# options with a value, then the operands. An option that is not here (`-S` of env carries a command) matches nothing.
STARTER_FORMS = {
    "timeout": r"(?:-[fpv]+\0|--(?:foreground|preserve-status|verbose)\0|-[fpv]*[ks]\0?[^\0]+\0"
               r"|--(?:kill-after|signal)[=\0][^\0]+\0)*(?:--\0)?[0-9.]+[smhd]?\0",
    "env": r"(?:-[iv]*\0|--(?:ignore-environment|debug)\0|-[iv]*[uC]\0?[^\0]+\0|--(?:unset|chdir)[=\0][^\0]+\0)*"
           r"(?:--\0)?(?:[A-Za-z_][A-Za-z0-9_]*=[^\0]*\0)*",
    "nice": r"(?:(?:-n\0?|--adjustment[=\0]|-)-?[0-9]+\0)*(?:--\0)?",
    "nohup": r"(?:--\0)?",
    "setsid": r"(?:-[cfw]+\0|--(?:ctty|fork|wait)\0)*(?:--\0)?"}


def starts_directly(argv, child):
    """True when the child (its argv) of a starter (`argv`) is the command that the starter names, also as a script that
    the kernel gave to its interpreter. Another child took the place of a program, for example of `bash -c 'printf x;
    exec watch.py'`: that program can have written into the output pipe before."""
    words = list(argv)
    while words and os.path.basename(words[0]) in STARTER_FORMS:  # a starter can start another one
        text = "".join(word + "\0" for word in words[1:])
        options = re.match(STARTER_FORMS[os.path.basename(words[0])], text)
        words = text[options.end():].split("\0")[:-1] if options else []
        for own in (list(child), list(child[1:])):
            if own and words and same_program(words[0], own[0]) and words[1:] == own[1:]:
                return True
    return False


def linux_waiting(pid, pause=0.02):
    """The children of `pid` when it waits for a child at two reads of /proc and does not run between them (the same
    context switch counts, one thread). A shell that does work of its own beside a wait, such as a loop of builtins,
    is not waiting. None when this is not proven. The timeout of uutils coreutils waits for SIGCHLD in sigtimedwait.
    Another program can wait there for another signal and then work, so that channel counts only for the system
    `timeout`, checked at both reads."""
    def read():
        with open(f"/proc/{pid}/wchan", encoding="ascii", errors="replace") as f:
            channel = f.read().strip().split(".")[0]
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as f:
            fields = dict(line.split(":", 1) for line in f if ":" in line)
        st = read_stat(pid)
        if channel not in WAIT_CHANNELS and not (
                channel == "do_sigtimedwait" and system_program(proc_exe(pid), proc_argv(pid), {"timeout"})):
            channel = None
        return (st[0], st[4], channel,
                *(fields[name].strip() for name in ("Threads", "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches")))
    try:
        first = read()
        if first[0] != "S" or not first[2] or first[3] != "1":
            return None
        with open(f"/proc/{pid}/task/{pid}/children", encoding="ascii") as f:
            kids = set(map(int, f.read().split()))  # A blocked process cannot start a child.
        time.sleep(pause)
        return kids if read() == first else None
    except (OSError, ValueError, KeyError, IndexError):
        return None


# The background shell of Claude Code, bash form: `source <snapshot> 2>/dev/null || true`, then its setup steps, then
# `eval '<command>' [< /dev/null] && pwd -P >| <file>`, each step joined with &&. A setup step passes only in one of
# these whole forms, as words after the quotes are read: a chain of the builtins shopt, setopt, unalias and unset with
# options and names only and output to /dev/null, with `|| true`; or the exact guard of LD_LIBRARY_PATH below, which
# loops only over the entries of that variable. Each other step, for example an export, a read, `&`, a loop or a
# substitution, keeps the shell a job.
CLAUDE_LIBRARY_GUARD = (
    'case ":${LD_LIBRARY_PATH:-/}:" in *[:\\;[:cntrl:]][!/]*) __cc_lib_rest="${LD_LIBRARY_PATH}:"; __cc_li'
    'b_kept=; __cc_lib_drop=; while :; do case "$__cc_lib_rest" in \'\') break;; esac; __cc_lib_size=${#__c'
    'c_lib_rest}; __cc_lib_entry="${__cc_lib_rest%%[:;[:cntrl:]]*}"; __cc_lib_rest="${__cc_lib_rest#"$__c'
    'c_lib_entry"?}"; case $((${#__cc_lib_rest} < __cc_lib_size)) in 0*) __cc_lib_drop=1; break;; esac; c'
    'ase "$__cc_lib_entry" in /*|\'$ORIGIN\'|\'$ORIGIN/\'*|\'${ORIGIN}\'|\'${ORIGIN}/\'*) __cc_lib_kept="${__cc_l'
    'ib_kept:+${__cc_lib_kept}:}$__cc_lib_entry";; *) __cc_lib_drop=1;; esac; done; case "$__cc_lib_drop"'
    ' in \'\') ;; *) ( LD_LIBRARY_PATH= ) 2>/dev/null && LD_LIBRARY_PATH="${__cc_lib_kept:-/dev/null/none}"'
    ';; esac; unset -v __cc_lib_rest __cc_lib_kept __cc_lib_entry __cc_lib_size __cc_lib_drop;; esac')
_SETUP = r"builtin (?:shopt|setopt|unalias|unset)(?: (?:-[a-z]+|--|[A-Za-z_][A-Za-z0-9_]*))*"
_SETUP_GROUP = rf"(?:\{{ {_SETUP}(?: ; {_SETUP})* ; \}}|{_SETUP})(?: 2 > /dev/null| > /dev/null 2 >& 1)?"
# The source step: only the first step of the form, and only of a snapshot of Claude Code (claude_snapshot). A later
# source step can run any file, so it keeps the shell a job.
CLAUDE_SOURCE = re.compile(r"source /[^\0]+ 2 > /dev/null \|\| true".replace(" ", "\0"))
# The setup steps after it, in any order: the builtins and the guard of LD_LIBRARY_PATH, no source.
CLAUDE_STEPS = tuple(re.compile(pattern) for pattern in (
    rf"{_SETUP_GROUP}(?: \|\| (?:true|:|{_SETUP_GROUP}))*".replace(" ", "\0"),
    r"\{ eval ".replace(" ", "\0") + re.escape(CLAUDE_LIBRARY_GUARD) + r" 2 > /dev/null \|\| : ; \}".replace(" ", "\0"),
))


CLAUDE_SNAPSHOT = re.compile(r"snapshot-(?:bash|zsh|sh)-[A-Za-z0-9-]+\.sh")
PLAIN_WORD = re.compile(r"[A-Za-z0-9_./@%+=,:-]+")  # no quote, no expansion, no glob


def clean_environ(entries):
    """True when no entry of a shell environment (a list of `NAME=value`, None when unread) can add shell code: an
    exported function of Bash (BASH_FUNC_<name>%%, or an old value that starts with `() {`), a startup file (BASH_ENV,
    ENV) or another name of SETUP_DENIED. Such code can replace a command of the launcher, also with a child that
    matches, or set an exit action."""
    if entries is None:
        return False
    for entry in entries:
        name, _, value = entry.partition("=")
        if name.startswith("BASH_FUNC_") or name in SETUP_DENIED or value.startswith("() {"):
            return False
    return True


def linux_environ(pid):
    """Linux: the environment of `pid` at its start, as Bash imports it, else None."""
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            return [os.fsdecode(entry) for entry in f.read().split(b"\0") if entry]
    except OSError:
        return None


def mac_environ(pid):
    """macOS: the environment of `pid` at its start (KERN_PROCARGS2: argc, executable, padding, argv, then the
    environment and the strings of the kernel), else None."""
    import ctypes

    try:
        mib = (ctypes.c_int * 3)(1, 49, pid)
        buf = ctypes.create_string_buffer(os.sysconf("SC_ARG_MAX"))
        size = ctypes.c_size_t(len(buf))
        if ctypes.CDLL(None).sysctl(mib, 3, buf, ctypes.byref(size), None, 0) or size.value < 4:
            return None
        argc, = struct.unpack_from("=i", buf)
        if not 1 <= argc <= size.value:
            return None
        raw = buf[4:size.value].partition(b"\0")[2].lstrip(b"\0").split(b"\0")
        if len(raw) <= argc:
            return None
        return [os.fsdecode(entry) for entry in raw[argc:] if entry]
    except (AttributeError, OSError, ValueError):
        return None


# The end of the background form of Claude Code in raw text: the argument of eval as single-quoted parts, with a single
# quote as "'" or \' between them (the standard forms), then the optional input and the save of the folder.
CLAUDE_EVAL = re.compile(r"&& eval ((?:'[^']*'|\"'\"|\\')+)(?: < /dev/null)? && pwd -P >\| [A-Za-z0-9_./@%+=,:-]+\Z")
CLAUDE_EVAL_PART = re.compile(r"'([^']*)'|\"'\"|\\'")
# The commands of the background form around the eval text (also inside the guard): a function of the snapshot with
# one of these names replaces the builtin.
CLAUDE_NAMES = {"eval", "pwd", "true", ":", "builtin", "unset", "unalias", "shopt", "setopt", "case"}
SNAPSHOT_LIMIT = 8 << 20  # bytes: a larger snapshot is not read, and the form stays a job


def claude_snapshot(path):
    """True for a snapshot of Claude Code: a regular file of this user, named snapshot-<shell>-<id>.sh, directly in
    the folder shell-snapshots of the configuration of Claude Code (CLAUDE_CONFIG_DIR, else ~/.claude). Claude Code
    writes that file. Any other sourced file can run work of its own, so it is no proof of the form."""
    folder = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "shell-snapshots")
    if not os.path.isabs(path) or not CLAUDE_SNAPSHOT.fullmatch(os.path.basename(path)):
        return False
    try:
        if os.path.realpath(os.path.dirname(path)) != os.path.realpath(folder):
            return False
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()


def unquoted_break(script):
    """True when the script has a newline, a carriage return or a `#` outside quotes, or an open quote. shlex reads
    these other than the shell does: the shell starts a new command at a newline, and a comment at a `#` that starts a
    word, so text after them can run work that the tokens do not show."""
    quote, i = None, 0
    while i < len(script):
        ch = script[i]
        if quote == "'":
            quote = None if ch == "'" else quote
        elif ch == "\\":
            i += 1
            if i >= len(script) or script[i] in "\n\r":
                return True  # a line continuation, or a backslash at the end
        elif ch in "\n\r":
            return True
        elif quote == '"':
            quote = None if ch == '"' else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#":
            return True
        i += 1
    return quote is not None


def claude_background_command(script):
    """The one command of the background form of Claude Code, else None. The first step sources the snapshot of
    Claude Code (claude_snapshot), and each later step before the eval is a known setup step (CLAUDE_STEPS, no
    second source): these run only
    builtins, so a child that runs the command shows that the shell has reached the eval. Raw text that the tokens
    can hide (unquoted_break) gives None, and the tokens keep each `#`."""
    if unquoted_break(script):
        return None
    lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        words = list(lexer)
    except ValueError:
        return None
    if words[-5:-1] != ["&&", "pwd", "-P", ">|"] or not PLAIN_WORD.fullmatch(words[-1]):
        return None
    words = words[:-5]
    if words[-2:] == ["<", "/dev/null"]:
        words = words[:-2]
    if len(words) < 4 or words[-3:-1] != ["&&", "eval"]:
        return None
    steps = "\0".join(words[:-3]).split("\0&&\0")
    if not CLAUDE_SOURCE.fullmatch(steps[0]) or not claude_snapshot(steps[0].split("\0")[1]):
        return None
    if not all(any(step.fullmatch(text) for step in CLAUDE_STEPS) for text in steps[1:]):
        return None
    command, raw = words[-1], CLAUDE_EVAL.search(script)
    # The raw argument of eval: one literal word of single-quoted parts and quoted single quotes, the same text as the
    # token, and no `$` or backtick in it. Else the outer shell expands it first, and eval runs the result as code.
    if (not raw or "".join("'" if part[1] is None else part[1] for part in CLAUDE_EVAL_PART.finditer(raw[1])) != command
            or "$" in command or "`" in command):
        return None
    names = shell_words(command)
    if names is None or snapshot_defines(steps[0].split("\0")[1], CLAUDE_NAMES | set(names)):
        return None
    return command


def snapshot_defines(path, names):
    """True when the snapshot of Claude Code at `path` defines a function or an alias of one of `names`, or cannot be
    read. Such a definition replaces that command of the background form, also with a child that matches."""
    try:
        data = read_regular(path, os.stat(path), SNAPSHOT_LIMIT)
    except OSError:
        return True
    if data is None:
        return True
    text = data.decode("utf-8", "replace")
    # A trap sets an action that runs after the command, at its exit or at a signal.
    if re.search(r"(?:^|[\s;&|(){}'\"`])trap(?![^\s;&|()])", text):
        return True
    # Each name= operand of an alias command (at the start of a line or after an operator) defines an alias, not only
    # the first one.
    for found in re.finditer(r"(?:^|[;&|(){}])[ \t]*(?:builtin[ \t]+)?alias[ \t]+([^\n]*)", text, re.M):
        lexer = shlex.shlex(found[1], posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        try:
            words = list(lexer)
        except ValueError:  # an open quote, also in prose that names the word alias: each `name=` word of the line
            words = re.findall(r"(?:^|(?<=[\s'\"]))([^\s'\"=]+=)", found[1])
        for word in words:
            if operator_word(word):
                break
            if "=" in word and word.split("=", 1)[0] in names:
                return True
    for name in names:
        word = re.escape(name)
        if re.search(rf"(?:^|[\s;&|(){{}}'\"$]){word}\s*\(\s*\)|\bfunction\s+{word}(?![^\s;&|(){{}}])"
                     rf"|\balias\s+(?:-\S*\s+)*['\"]?{word}=", text):
            return True
    return False


# The background form of a wait in Pi (WAIT_FORMS): a poll of its log in the shell, at most 150 short sleeps.
PI_WAIT_FORM = ("nohup <command> > <log> 2>&1 </dev/null & for i in $(seq 150); do [ -s <log> ] && break; sleep 0.2; "
                "done; cat <log>")
_head, *_rest = PI_WAIT_FORM.split("<log>")
PI_WAIT = re.compile(re.escape(_head).replace(re.escape("<command>"), "(?P<command>.+)")
                     + r"(?P<log>[A-Za-z0-9_./@%+=,:-]+)"  # one plain word: no quote, no expansion
                     + "".join(re.escape(part) + "(?P=log)" for part in _rest[:-1]) + re.escape(_rest[-1]))


def pi_background_wait(script):
    """(command, log) of the background form of a wait in Pi, else None."""
    match = PI_WAIT.fullmatch(script)
    return (match["command"], match["log"]) if match else None


def mac_pi_poll(shell, child):
    """macOS: True when `child` ((path, argv)) is a step of the poll of the Pi form that the shell `shell` runs: its
    `seq 150`, a `sleep 0.2` or the `cat <log>` at its end."""
    _, argv = shell
    form = pi_background_wait(argv[2]) if len(argv) == 3 and argv[1] == "-c" else None
    if not form or not child or not child[1]:
        return False
    name = os.path.basename(child[0])
    return (name == os.path.basename(child[1][0])
            and (name, *child[1][1:]) in (("seq", "150"), ("sleep", "0.2"), ("cat", form[1])))


def mac_wait_launcher(pid, wrapper, children):
    """macOS: True when the wrapper `pid` (path, argv) shows that its only work is the wait below it, one of `children`
    ((path, argv) each). ps shows no wait channel there, so a shell could run builtins beside the wait. A starter only
    starts its child. It counts by its name: macOS has no `timeout`, so that comes from Homebrew, not from /usr/bin.
    A shell passes only when its environment adds no shell code (clean_environ) and its whole script is a known form
    around the command of a child: the command alone (also after exec), the background form of Claude Code, or the
    background form of Pi with its poll (mac_pi_poll). Each other shell stays a job."""
    path, argv = wrapper
    if os.path.basename(path) in WAIT_STARTERS:
        return True
    if len(argv) != 3 or argv[1] != "-c" or not clean_environ(mac_environ(pid)):
        return False
    script = argv[2]
    command = (claude_background_command(script) or (pi_background_wait(script) or (None,))[0]
               or (script[5:] if script.startswith("exec ") else script))
    # A launcher such as /usr/bin/python3 can start the real program under its full path: argv[0] by its name too.
    return any(command in (shlex.join(args), shlex.join([os.path.basename(args[0]), *args[1:]]))
               for _, args in children if args)


# The operators of one pipeline with redirections. Each other operator (a list, a background job, a subshell, a here
# document) keeps the shell a job.
PIPELINE_OPERATORS = {"|", ">", ">>", "<", ">&", "<&", ">|", "&>", "&>>"}
REDIRECTIONS = PIPELINE_OPERATORS - {"|"}
LIST_OPERATORS = {";", "&&", "||"}
# An allow list, not a deny list: the last command of a launcher runs one of these programs, by name or by path: the
# interpreter of the skill, a shell that runs a launcher script, a starter, or a display filter of a wait
# (wait_filters). Each other word, a builtin such as eval, trap, builtin, command, exec or source included, an
# assignment before the command too, keeps the shell a job: it can run work after the wait.
LAUNCH_COMMANDS = re.compile(r"(?:/[^/]+)*/?(?:python3?(?:\.[0-9]+)?|bash|sh|tail|cut|"
                             + "|".join(sorted(WAIT_STARTERS)) + ")")
# The setup statements of a launcher script before its last line: `set` with these options, `sleep <word>`, and
# assignments to a name outside SETUP_DENIED (these variables run or change shell text later).
SETUP_SET = {"-u", "-e", "-eu", "-ue", "-o", "-eo", "-uo", "-euo", "-ueo", "pipefail"}
SETUP_DENIED = {"PS4", "PROMPT_COMMAND", "BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS"}
ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.S)
SCRIPT_LIMIT = 65536  # bytes: a larger launcher script is no known form


def shell_words(text):
    """The words and operators of one line of shell text, else None when the tokens can hide text (unquoted_break)."""
    if unquoted_break(text):
        return None
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return None


def operator_word(word):
    return all(ch in "();<>|&" for ch in word)


def plain_expansion(word):
    """False when the shell can run a command while it expands the word: a command or process substitution, or the
    old arithmetic form. The tokens have no quotes, so a quoted `$(` counts too (the safe direction)."""
    return not any(mark in word for mark in ("`", "$(", "$[", "<(", ">("))


def split_words(words, operators):
    parts, part = [], []
    for word in words:
        if word in operators:
            parts.append(part)
            part = []
        else:
            part.append(word)
    return [*parts, part]


def command_words(words):
    """The words of one simple command without its redirections, else None for another operator or a word that can
    run a command (plain_expansion). A number before a redirection is its descriptor."""
    simple, i = [], 0
    while i < len(words):
        word = words[i]
        if not plain_expansion(word):
            return None
        if operator_word(word):
            if word not in REDIRECTIONS or i + 1 >= len(words) or operator_word(words[i + 1]) \
                    or not plain_expansion(words[i + 1]):
                return None
            if simple and simple[-1].isdigit():
                simple.pop()
            i += 2
            continue
        simple.append(word)
        i += 1
    return simple


def same_program(word, arg):
    """True when the command word `word` can have started a child with argv[0] `arg`. A word with a `/` needs the same
    text. A word without one is a lookup on PATH (the environment and snapshot checks exclude a function or an alias),
    and a launcher on PATH, such as a pyenv shim, can exec the real program under its absolute path: the word itself
    or an absolute path that ends in /<word> passes."""
    return arg == word or ("/" not in word and arg.startswith("/") and arg.endswith("/" + word))


def launch_matches(words, children):
    """True when `words` are one pipeline, and each command of it runs a program of LAUNCH_COMMANDS that a distinct
    child of `children` ((path, argv) each) runs with the same words. A word with an expansion stands for one argument
    (a split or an empty expansion gives another count: no match). The command word itself has no expansion. A display
    filter left over is no part of the pipeline: a program that this shell replaced can have started it on other work."""
    free = [tuple(args) for _, args in children if args]
    left = [tuple(args) for path, args in children if args and display_filter(path, args)]
    if not words or not free:
        return False
    for segment in split_words(words, {"|"}):
        simple = command_words(segment)
        if not simple or "$" in simple[0] or not LAUNCH_COMMANDS.fullmatch(simple[0]):
            return False
        match = next((args for args in free if len(args) == len(simple) and same_program(simple[0], args[0])
                      and all("$" in word or word == arg for word, arg in zip(simple[1:], args[1:]))), None)
        if match is None:
            return False
        free.remove(match)
        if match in left:
            left.remove(match)
    return not left


def setup_statement(words):
    """True for a known setup statement of a launcher script (SETUP_SET, SETUP_DENIED)."""
    if not words:
        return False
    if words[0] == "set":
        return len(words) > 1 and all(word in SETUP_SET for word in words[1:])
    if words[0] == "sleep":
        return len(words) == 2 and not operator_word(words[1]) and plain_expansion(words[1])
    return all((match := ASSIGNMENT.fullmatch(word)) and match[1] not in SETUP_DENIED and plain_expansion(match[2])
               for word in words)


def read_regular(path, info, limit=SCRIPT_LIMIT):
    """The bytes of the regular file `info` (an os.stat result) through `path`, else None. The caller checked the
    type before the open: no open of a pipe, which would take bytes from its reader. The open does not block, and the
    descriptor must be the same regular file. At most `limit` bytes."""
    handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0))
    try:
        now = os.fstat(handle)
        if not stat.S_ISREG(now.st_mode) or (now.st_dev, now.st_ino) != (info.st_dev, info.st_ino):
            return None
        chunks, size = [], 0
        while size <= limit:
            chunk = os.read(handle, limit + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return None if size > limit else b"".join(chunks)
    finally:
        os.close(handle)


def script_lines(text):
    """The commands of a launcher script, one logical line each, without blank and comment lines, else None. Bash ends
    a comment at its newline, also after a backslash, so a comment line that ends in a backslash gives None: the next
    line is a command. A backslash at the end of another line joins the next line, as in Bash (the two characters go
    away); a continued line that reaches a comment or the end of the file gives None."""
    lines, current = [], None
    for raw in text.split("\n"):
        line = raw.lstrip() if current is None else current + raw
        if current is None and line.startswith("#"):
            if line.rstrip().endswith("\\"):
                return None
            continue
        if (len(line) - len(line.rstrip("\\"))) % 2:  # an odd count: the last backslash is not escaped
            current = line[:-1]
            continue
        current = None
        if line.strip():
            lines.append(line.strip())
    return None if current is not None else lines


def linux_script_ends(pid, argv, children):
    """Linux: True when the bash `pid` runs a script file (`bash <file> [arguments]`), a regular file, has read that
    file to its end, each line before the last is setup (setup_statement), and the last line runs the command of a
    child (launch_matches). Bash reads a script one command at a time and keeps the offset of its descriptor at the end
    of the command that runs, so the command that runs now is the last one, and the setup set no exit action: the
    shell has no work after it. Descriptor 255 is never opened unless it is a regular file: a pipe there carries the
    commands of Bash. Any other form, or a file that cannot be read, gives False."""
    try:
        if len(argv) < 2 or argv[1].startswith("-") or os.path.basename(proc_exe(pid) or "") != "bash":
            return False
        fd = f"/proc/{pid}/fd/255"
        info = os.stat(fd)  # the open file itself, without an open
        script = argv[1] if os.path.isabs(argv[1]) else os.path.join(os.readlink(f"/proc/{pid}/cwd"), argv[1])
        named = os.stat(script)
        if (not stat.S_ISREG(info.st_mode) or info.st_size > SCRIPT_LIMIT
                or (named.st_dev, named.st_ino) != (info.st_dev, info.st_ino)):
            return False
        with open(f"/proc/{pid}/fdinfo/255", encoding="ascii") as f:
            pos = int(next(line.split()[1] for line in f if line.startswith("pos:")))
        data = read_regular(fd, info)
        if data is None or pos > len(data) or data[pos:].strip():
            return False
        lines = script_lines(data.decode("utf-8"))
        if not lines:
            return False
        for line in lines[:-1]:
            words = shell_words(line)
            if words is None or not all(setup_statement(part) for part in split_words(words, LIST_OPERATORS)):
                return False
        words = shell_words(lines[-1])
        return words is not None and launch_matches(words, children)
    except (OSError, ValueError, StopIteration, UnicodeDecodeError, IndexError):
        return False


def linux_wait_launcher(pid, wrapper, children):
    """Linux: True when the wrapper (path, argv) has no work after the wait that it waits for (linux_waiting proves
    that it does no work beside it). A starter only starts its child, when it is the system program (system_program):
    another program with that name can work after the wait. A shell passes in these forms only: a script of
    one pipeline, or the background form of Claude Code or of Pi around one pipeline, whose commands match its
    children (`children`, (path, argv) each; launch_matches), or a script file that has reached its last line
    (linux_script_ends). Each shell needs an environment that adds no shell code (clean_environ). Each other shell
    stays a job: it can run work after the wait."""
    path, argv = wrapper
    if os.path.basename(path) in WAIT_STARTERS:
        return system_program(path, argv, WAIT_STARTERS)
    if not clean_environ(linux_environ(pid)):
        return False
    if len(argv) == 3 and argv[1] == "-c":
        script = argv[2]
        command = claude_background_command(script) or (pi_background_wait(script) or (None,))[0] or script
        words = shell_words(command)
        return words is not None and launch_matches(words, children)
    return linux_script_ends(pid, argv, children)


DISPLAY_FILTERS = {"tail": r"-(?:n ?)?[0-9]+", "cut": r"-c ?[0-9,-]+"}


def display_filter(path, argv):
    """True for the system `tail` or `cut` with a numeric option only."""
    return (system_program(path, argv, DISPLAY_FILTERS)
            and re.fullmatch(DISPLAY_FILTERS[os.path.basename(argv[0])], " ".join(argv[1:])) is not None)


# The commands of herdr-core that a wait of this skill polls with. None of them types into a terminal or changes one.
POLL_COMMANDS = {"get", "ls", "read", "wait"}


def wait_poll(current, parent, pane, own, interpreter, cli, sent):
    """True when a child (path, argv) of a verified wait on the task pane `pane` is a command that watch.py itself runs
    (--follow: `pane` is the set of follow_panes, and only their `get` counts): its ask.py on that pane (`sent`: an ask.py that can still send has its receipt), a read of that pane or a list from
    herdr-core (`cli`: its path as the wait finds it), the `get` of its caller check (`own`: its own terminal), or the
    `ps` of a parent lookup on macOS. The copy of the wait before the start of such a command counts too. Each other child
    is work that a program started before the wait replaced it: a shell runs the last command of `bash -c` in its own
    process, also with no written `exec`. A child of a wait that ended during the scan (no launch in `parent`) has no
    proof."""
    if not current or not parent:
        return False
    path, argv = current
    if current == parent or path == "/bin/ps" and argv[1:4] == ("-o", "ppid=", "-p"):
        return True
    if path == interpreter and runs_skill_script(None, argv) == "ask.py":
        return argv[2:3] == (pane,) and ("--wait-only" in argv or sent(argv[2:]))
    if not cli:
        return False
    # A script, then a program: its called name alone proves nothing.
    args = argv[2:] if argv[1:2] == (cli,) else argv[1:] if argv[0] == cli and path == os.path.realpath(cli) else ()
    return bool(args) and args[0] in POLL_COMMANDS and (
        args[0] == "ls" or args[1:2] == (pane,) or args[:2] == ("get", own)
        or isinstance(pane, frozenset) and args[0] == "get" and len(args) > 1 and args[1] in pane)


def ends_now(pid, mac):
    """True when a process with no readable launch is at its end: it is gone, or a zombie, within 0.2 seconds. A process
    that exits loses its launch some time before that. Another one, for example a hidden process, stays unproven."""
    for _ in range(20):
        if absent_pid(pid) or not mac and (proc_stat(pid) or "-")[0] in ("Z", "X"):
            return True
        time.sleep(0.01)
    return False


def wait_cli(pid):
    """The herdr-core command that the wait `pid` finds in its own PATH."""
    entries = (mac_environ if sys.platform == "darwin" else linux_environ)(pid) or ()
    return hc_command(next((entry[5:] for entry in entries if entry.startswith("PATH=")), None))


def task_waits(candidates, parents, launch, interpreter, *, mac=False, holders=(), waiting=None, polls=None,
               authority=None):
    """Recognize an open wait first. Walk up its launch chain, never back down into sibling work.

    A wrapper joins the chain only when it waits for its children (`waiting`, Linux), has no work after that wait
    (linux_wait_launcher), and each child is in the chain or a filter that passes. delegate.py, a script of this skill, joins by its launch. With `waiting` None (macOS) ps
    shows no wait channel, so a wrapper joins only on positive evidence (mac_wait_launcher). `holders`: the processes
    that can hold a pipe of the chain (wait_filters). A shell of the chain that holds the output pipe of the wait counts
    as another writer there: its builtins and its other children can have written into it. So does a starter whose
    child is not the command that it names (starts_directly). A filter passes only below a wrapper that passes: that
    shell is proven to run exactly the pipeline of the wait. Each other filter, for example the parent or a child of
    the wait, can hold the work of a program that the wait replaced (`exec`). `polls`: a set that gets
    the steps of a Pi poll that pass (mac_pi_poll). `authority`: (space, old coordinator) for open_task_wait; None
    passes no wait."""
    waits, wrappers, origins, filters, ledgers = set(), set(), set(), set(), {}
    delegates, shells, launches = set(), set(), {}
    panes, own = {}, authority and authority[1].get("address")  # the task pane of each wait and of its polls
    for pid in candidates:
        parent = parents[pid]
        current = launch(pid)
        if not current:
            if parent in waits and ends_now(pid, mac):
                waits.add(pid)  # A poll of the wait that ended during the scan.
            continue
        path, argv = current
        launches[pid] = current
        if parent in waits and wait_poll(current, launches.get(parent), panes.get(parent), own, interpreter, wait_cli(parent),
                                         lambda args: open_task_wait(args, ledgers, sent=True, authority=authority)):
            panes[pid] = panes.get(parent)
            waits.add(pid)  # The verified watcher's own polls. Wrappers join only in the reverse pass.
            continue
        if path == interpreter:
            script = runs_skill_script(pid, argv)
            if script == "delegate.py":
                delegates.add(pid)
                wrappers.add(pid)
            elif script == "watch.py" and (names := follow_panes(tuple(argv[2:]), ledgers, authority)):
                panes[pid] = names
                waits.add(pid)
                origins.add(pid)
            elif ((script == "watch.py" or (parent in delegates and script == "ask.py"))
                  and (pane := open_task_wait(argv[2:], ledgers, sent=script == "ask.py", authority=authority))):
                panes[pid] = pane
                waits.add(pid)
                origins.add(pid)
        elif os.path.basename(path) in WAIT_WRAPPERS:  # a candidate only: linux_wait_launcher or mac_wait_launcher
            wrappers.add(pid)
            if os.path.basename(path) not in WAIT_STARTERS:
                shells.add(pid)
        elif display_filter(path, argv):
            filters.add(pid)  # A display filter, only on the output pipe of a wait (wait_filters).
    chain, proofs = set(), {}
    for pid in reversed(candidates):  # Each child comes before its parent.
        if (pid in origins or pid in chain) and parents[pid] in wrappers:
            chain.add(parents[pid])
    replaced = {pid for pid in wrappers - delegates - shells for child in candidates
                if parents[child] == pid and not (child in launches and starts_directly(launches[pid][1], launches[child][1]))}
    while True:  # A wrapper that is no proven wait can make a filter, and with it the wrapper above, a job.
        found = wait_filters(origins, waits | (chain - shells - replaced), filters, holders, mac)
        kept = set()
        for pid in reversed(candidates):
            inner = origins | kept
            if pid not in chain or not any(parents[child] == pid for child in inner):
                continue
            if pid in delegates:
                kept.add(pid)
                continue
            if waiting is None:
                if mac_wait_launcher(pid, launches[pid], [launches[c] for c in inner if parents[c] == pid]):
                    kept.add(pid)
                continue
            if pid not in proofs:
                children = [launches[c] for c in candidates if parents[c] == pid and c in launches]
                proofs[pid] = waiting(pid) if linux_wait_launcher(pid, launches[pid], children) else None
            if proofs[pid] is not None and proofs[pid] <= inner | found:
                kept.add(pid)
        if kept == chain:
            steps = {pid for pid in candidates if waiting is None and parents[pid] in kept
                     and mac_pi_poll(launches[parents[pid]], launches.get(pid))}
            if polls is not None:
                polls.update(steps)
            return waits | kept | {pid for pid in found if parents[pid] in kept} | steps
        chain = kept


def mac_helpers(harness, chain, table, jobs, authority=None):
    """Verify the server's channels and each link of its subtree, parent before child."""
    if not jobs or harness not in HARNESSES:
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
        raise UnstableHelpers("the terminal agent changed during the job scan")
    candidates = [p for p in candidates if before[p] and before[p][0] == table[p][0]]
    helpers, tools = set(), set()
    direct = [pid for pid in candidates if table[pid][0] == agent]
    first = mac_channels(agent, direct)
    if first:
        commands = mac_server_commands(harness)
        second = mac_channels(agent, direct)
    for pid in candidates:
        parent, _, name = table[pid]
        if parent in tools:
            tools.add(pid)  # A descendant needs neither inherited streams nor the server's session.
        elif name == "caffeinate" and mac_caffeinate(mac_launch(pid)):
            helpers.add(pid)
        elif pid in first and first[pid] == second.get(pid):
            try:
                if harness == "pi" and os.getsid(pid) != pid:
                    continue
            except OSError:
                continue
            if mac_server_launch(pid, commands):
                tools.add(pid)
    helpers.update(tools)
    polls = set()
    helpers.update(mac_task_waits([pid for pid in candidates if pid not in helpers], table, [agent, *candidates],
                                  polls, authority))
    # A short-lived direct child can also spoil the shared lsof read for other servers. A step of a Pi poll (a
    # `sleep 0.2`) ends often: its confirmed exit is no change. A changed live identity always is.
    # The exception holds only when the first read after the scan already found no process: a replacement that ends
    # before a second read is still a change.
    after = {p: _mac_process(p) for p in helpers | set(direct) | {agent}}
    changed = [p for p, seen in after.items() if seen != before[p]]
    if not mac_agent(agent, harness) or any(
            not (p in polls and p not in direct and after[p] is None and absent_pid(p)) for p in changed):
        raise UnstableHelpers("a helper or the terminal agent changed during the job scan")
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


def mac_jobs(root, harness=None, *, retired=False, authority=None):
    """Check the complete terminal tree, including siblings of the agent under an interactive shell."""
    for _ in range(2):
        table, kids, pid = mac_process_list()
        if all(parent <= 1 or parent in table for parent in kids):
            break
    else:
        raise ValueError("ps omitted a parent process")
    if retired:
        # Adoption runs in the successor. Only the old root is exempt, not a presumed shell or agent below it.
        pid = root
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
    helpers = mac_helpers(harness, chain if retired else chain[2:], table, jobs, authority)  # omit ps and handoff.py
    return [job for job in jobs if job["pid"] not in helpers]


def scan_jobs(agent, root=None, harness=None, *, retired=False, authority=None):
    """(coverage, jobs, detail). `authority`: (space, record of the old coordinator with its address); without it no
    ledger wait passes (open_task_wait)."""
    mac = sys.platform == "darwin"
    if not mac and not sys.platform.startswith("linux"):
        return "unsupported", [], f"Linux /proc job protection is unavailable on {sys.platform}"
    # A poll can end mid-scan. Rebuild the entire tree and all proofs once, still under the caller's lock.
    for attempt in range(2):
        try:
            jobs = (mac_jobs(root, harness, retired=retired, authority=authority) if mac
                    else long_commands(agent, authority=authority))
            return ("jobs_found" if jobs else "no_jobs"), jobs, ""
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as exc:
            if isinstance(exc, UnstableHelpers) and not attempt:
                continue
            return "unknown", [], f"cannot check for running jobs on macOS ({exc})" if mac else str(exc)


# The end of each refusal that offers --allow-jobs: its --owner-word gives no target.
KEEP_TARGET = ("These words count only for the jobs: keep a target that the owner chose, and add --target-word \"<the words "
               "that choose it>\".")


def wait_gate(jobs, seconds, pause=JOB_POLL):
    """Wait until each command of `jobs` ends. Exit with jobs_running and the list when `seconds` pass first."""
    what = ("possible jobs of this pane" if sys.platform == "darwin"
            else "long command(s) at risk when the pane closes (wait gate)")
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
                      else "these long commands still run and can end with the pane: ")
            fail(reason
                 + "; ".join(f"PID {j['pid']}" + (f" started {j['started']}" if "started" in j else "")
                             + f" `{j['command']}`" for j in running)
                 + ". Nothing was started. Wait for them (--job-wait SECONDS) or stop them on purpose, then run the "
                 "handoff again; or start such a command in a worker pane. Only on the word of the owner: "
                 "--allow-jobs " + ",".join(str(j["pid"]) for j in running) + " --owner-word \"<the words>\" lets them "
                 "end with the pane. " + KEEP_TARGET, EXIT["jobs_running"])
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
            allowed_roles=(RETIRED_ROLE,), app=None, remove=True):
    """Retry only a verified live sender. A direct retry already has a detached removal observer."""
    for attempt in range(tries):
        state, term = core_get(address)
        if state == "not_found":
            return "removed"
        if state == "ok":
            if not verify_old_terminal(term, address, space, pid, created_ms, allowed_roles=allowed_roles):
                return "failed"
            if term.get("state") != "finished":
                if term.get("state") != "live" or live_app(term) != app or not record_absent(address):
                    return "failed"
                hc("kill", address, "--json", timeout=30)
            result = remove_when_finished(address, space, created_ms=created_ms, pid=pid,
                                          allowed_roles=allowed_roles, remove=remove)
            if result != "live":
                return result
        if attempt + 1 < tries:
            time.sleep(pause)
    return "failed"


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
    if not isinstance(spec, list) or len(spec) not in (10, 11):
        return EXIT["usage"]
    address, space, pid, created_ms, agent, sender, jobs, limit, standby, app = spec[:10]
    reference = spec[10] if len(spec) == 11 else None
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
    data = None
    if reference:
        try:
            data = attempts.read_attempt(*reference)
            if (data["old"] != dict(pane=address, pid=pid, created_ms=created_ms, app=app)
                    or data["space"] != space or attempts.journal(data) != ("recorded", "delivered", "committed")):
                return EXIT["close_failed"]
        except attempts.BAD_DATA:
            return EXIT["close_failed"]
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
                return EXIT["close_failed"]  # The detached observer of the close writes the cleanup row.
            time.sleep(0.2)
    end = time.monotonic() + limit
    while any(alive(*job) is not False for job in jobs):
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(JOB_POLL, remaining))
    result = end_old(address, space, created_ms, pid, app=app, remove=bool(jobs or not reference))
    if jobs:  # Protected jobs: this watchdog is the only observer. A close retry leaves the row to the observer.
        record_cleanup(data, result)
    return EXIT["done"] if result in ("finished", "removed") else EXIT["close_failed"]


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


def start_watchdog(me, workspace, created_ms, pid, agent, app, reference=None, jobs=(), limit=JOB_LIMIT, timeout=0):
    """Start a child in its own session. No helper takes descriptors or sends process signals."""
    sender = proc_stat(os.getpid())
    if not (sender and can_stop_agent(agent, pid) and _valid_created_ms(created_ms)):
        return None
    spec = [me, workspace, pid, created_ms, agent, [os.getpid(), sender[4]],
            [[j["pid"], j["start"]] for j in jobs], limit,
            min(MAX_STANDBY, timeout + 3 * ASK_GRACE + 2 * SEND_SECONDS + REMOVE_SECONDS + SEND_WAIT), app, reference]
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
    if opts.get("target_word"):
        cmd += ["--owner-word", opts["target_word"]]  # the record of the new coordinator keeps it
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


def start_prompt(path, me, attempt):
    script = shlex.quote(os.path.join(HERE, "handoff.py"))
    return (f"Request {uuid.uuid4().hex}. Read the handoff file {path}. Prepare to take over as coordinator from pane {me} "
            f"and to supervise any open task panes that the file lists. Reply with one line that starts with {MARKER} and "
            f"names your first next step, for example: {MARKER}. First step: read the open waits. End this turn without "
            f"starting work. Wait for 'Request {attempt}.' from {me}. "
            "If the next input is different or mixed with other text, run this first: "
            f"`python3 {script} --reconcile --attempt {attempt}`. Follow the report's next step. Never repeat a send.")


def ask(pane, prompt, timeout, harness, sid, pin=None, grace=ASK_GRACE):
    """Validate the whole private receipt. No public ask.py output is a handoff receipt."""
    cmd = [sys.executable, os.path.join(HERE, "ask.py"), pane, "--text", prompt, "--timeout", str(timeout),
           "--handoff", json.dumps([harness, sid, pin])]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + grace)
    except subprocess.TimeoutExpired:
        return None, f"ask.py did not end within {timeout + grace} seconds"
    except OSError as exc:
        # Only a failed exec names the file. Without a filename ask.py can have run, so its send is not known.
        return None, f"{NOT_STARTED if exc.filename else 'ask.py failed to run'}: {exc.strerror}"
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
            if pin and path == pin[0] and reason == NOT_DELIVERED:
                return NOT_DELIVERED, reason
            if pin and reason.startswith(NOT_TYPED):
                return None, reason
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


def row_name(key):
    """The name of a ledger row in the work prompt: its key when the key is plain text."""
    return f"row {key}" if isinstance(key, str) and re.fullmatch(r"[0-9A-Za-z_-]{1,64}", key) else "a row"


def finite_number(value):
    """True for an int or a float (not a bool) that converts to a finite float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # an int too large for a float
        return False


def prompt_text(value):
    """True for text that the work prompt and a process argument can carry: UTF-8 encodable, with no NUL."""
    if not isinstance(value, str) or "\0" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:  # for example an unpaired surrogate from a JSON escape
        return False
    return True


def shown_row(key, task):
    """True when second_prompt can name the row: each field that it reads has its type, each text that it shows
    (name, pane, result, files.prompt) is prompt_text, and the deadline is a finite number."""
    files = task.get("files")
    return (key == task.get("key") and bool(re.fullmatch(r"[0-9a-f]{16}", key))
            and prompt_text(task.get("pane")) and _valid_created_ms(task.get("created_ms"))
            and finite_number(task.get("deadline")) and (files is None or isinstance(files, dict))
            and all(task.get(field) is None or prompt_text(task[field]) for field in ("name", "result"))
            and ((files or {}).get("prompt") is None or prompt_text(files["prompt"])))


def wait_files(files):
    """True when the watcher of a recorded wait can use the task files of its row: each path of task_files
    (TASK_FILES) is prompt_text and absolute, as watch.py --register writes it. A row that is only named in the work
    prompt needs no such path."""
    return isinstance(files, dict) and all(prompt_text(files.get(name)) and os.path.isabs(files[name])
                                           for name in TASK_FILES)


def held_sends(space, me, created_ms, until, waits=None, since=None):
    """Wait for the old pane's own sends, not the task results. Never claim or resend a task.

    Return (held, unread, open_now). held: the open tasks of the old pane without a send receipt, and with `waits`
    (the snapshot of wait_record, after the commit) each recorded wait that ended blocked before its text went in, and
    each such task of the old pane that ended at or after `since` (the start of this attempt), a refusal of the handoff
    guard too: an older one was the decision of the old coordinator. unread: the names of the rows (or the ledger) that
    cannot be checked; such a row gets no command. open_now: with `waits`, the keys of the recorded waits that this read
    still gives unchanged and that pass shown_row and wait_files, so that their --handoff command can pass; else None.
    The read holds the ledger lock."""
    recorded = {wait["key"]: wait for wait in (waits or {}).get("open_waits", [])}

    def refused_now(task):
        """A send of the old pane that ended in this attempt: each writer of an outcome dates it (`at`), a refusal of
        the guard too. A guard refusal of an earlier attempt that was rolled back is no decision of this one."""
        outcome = task.get("outcome") or {}
        return since is not None and finite_number(outcome.get("at")) and outcome["at"] >= since

    def unreadable(key):
        unread.append(row_name(key))
        if open_now is not None:
            open_now.discard(key)  # a row named as unreadable gets no command

    while True:
        held, unread, open_now = {}, [], (set() if waits is not None else None)
        try:
            with ledger_locked(space):
                tasks = ledger_read(space)["tasks"]
        except LedgerError as exc:
            print(f"Warning: cannot check the held sends: {exc}. The successor must check the ledger.", flush=True)
            return {}, ["the task ledger"], None
        now = time.time()
        for key, task in tasks.items():
            try:
                known = key in recorded and handoff_wait(task) == recorded[key]
                owner = task.get("owner")
                mine = (isinstance(owner, dict) and owner.get("address") == me
                        and owner.get("created_ms") == created_ms and task.get("space") == space)
                # After the commit, a send that ended before its text went in: the guard of ask.py refused a claim
                # after the snapshot, or a question came first in this attempt. No wait reads it, and its decision
                # comes first.
                unsent = (waits is not None and task.get("state") == "blocked" and task.get("send") == "not_sent"
                          and (key in recorded or (mine and refused_now(task))))
                # As handoff_wait: an open send or an interrupted watcher of the old pane, not a final task or a
                # decision.
                pending = (mine and (task.get("state") in ("requested", "sent") or (
                    task.get("state") == "blocked" and (task.get("outcome") or {}).get("exit") in (129, 143)))
                    and task.get("send") not in ("none", "not_sent")
                    and not (task.get("send") == "sent" and type(task.get("sent_turn")) is int))
                if not (known or unsent or pending):
                    continue
                # Each row that gets a line or a command passes the checks of the work prompt first: a recorded wait
                # too, because its watcher reads the same fields, and also its task files.
                if not shown_row(key, task) or (known and not wait_files(task.get("files"))):
                    unreadable(key)
                    continue
                if known:
                    open_now.add(key)
                if unsent or (pending and task["deadline"] > now):
                    held[key] = task
            except (AttributeError, TypeError, ValueError, OverflowError, UnicodeError):
                # One unreadable row must not stop the handoff or hide the other sends. It is named, and it gets no
                # command: the successor checks the ledger for it.
                unreadable(key)
        remaining = until - time.monotonic()
        if remaining <= 0 or not any(t.get("send") in ("requested", "sending") for t in held.values()):
            return held, unread, open_now
        time.sleep(min(0.5, remaining))


def wait_record(space, old, pane):
    """Snapshot after the retirement and before the unlink, while the caller still has its coordinator record. Not a
    claim on any task. The read holds the ledger lock, and a registration passes its last guard check under the same
    lock: a registration after this read meets the retired label. A claim after this read starts ask.py after the
    retirement, which the guard refuses. So each row that can still send is in this snapshot.

    Return (info, rejected). info goes into the acceptance row. A wait joins open_waits only when it passes shown_row
    and wait_files, because its watcher reads the same fields and the task files. rejected: the names (row_name) of the
    rows that cannot be checked or shown; the work prompt names them, with no command."""
    new = read_record(pane) or {}
    info = {"space": space, "old_created_ms": old.get("created_ms"), "new_created_ms": new.get("created_ms"),
            "open_waits": []}
    rejected = []

    def bad(key):
        info["wait_error"] = True
        rejected.append(row_name(key))
    try:
        with ledger_locked(space):
            tasks = ledger_read(space)["tasks"]
    except LedgerError as exc:
        print(f"Warning: cannot list open waits: {exc}. The successor must check the ledger.", flush=True)
        info["wait_error"] = True
        return info, rejected
    for key, task in tasks.items():
        try:
            if (key != task.get("key") or task.get("space") != space
                    or (task.get("outcome") is not None and not isinstance(task["outcome"], dict))
                    or not isinstance(task.get("owner"), dict) or not isinstance(task.get("pane"), str)
                    or (task.get("result") is not None and not isinstance(task["result"], str))
                    or not _valid_created_ms(task.get("created_ms")) or not finite_number(task.get("deadline"))
                    or type(task.get("attempt")) is not int):
                bad(key)
                continue
            wait = handoff_wait(task)
            if wait and task_authority(task, old, allow_ended=False)[0]:
                if not shown_row(key, task) or not wait_files(task.get("files")):
                    bad(key)
                    continue
                info["open_waits"].append(wait)
        except (AttributeError, TypeError, ValueError, OverflowError, UnicodeError, OSError):
            # One unreadable row must not roll back the handoff or hide the other waits.
            bad(key)
    return info, rejected


def record_handoff(path, me, pane, name, status, cause=None, roles=None, account=None, waits=None, attempt=None,
                   commit=None, verify=None, cleanup=None):
    """Append a row. For a transfer, publish its marker while still holding the journal lock."""
    record_file = str(attempts.journal_path(path))
    entry = {"time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "old_pane_id": me, "new_pane_id": pane, "new_name": name, "handoff_file": path, "status": status}
    entry["attempt"] = attempt or uuid.uuid4().hex
    if roles is not None:
        entry["roles"] = roles
    if account is not None:
        entry["account"] = account
    if status == "cleanup":
        entry["cleanup"] = cleanup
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
            if status == "cleanup":
                f.seek(0)
                with os.fdopen(os.dup(f.fileno()), "rb") as stream:
                    if attempt in attempts.cleanup_rows(stream):
                        raise FileExistsError("cleanup already recorded")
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
            if commit or status in ("cleanup", "adopted"):
                os.fsync(f.fileno())
                attempts.sync_dir(os.path.dirname(record_file))
            if commit:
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


def record_cleanup(data, state):
    """Only the observer of a delivered or adopted transfer records its terminal result."""
    if data is None:
        return
    new = data["candidate"]
    try:
        record_handoff(data["handoff_file"], data["old"]["pane"], new["pane"], new["name"], "cleanup",
                       attempt=data["attempt"], cleanup=state)
    except FileExistsError:
        return  # Another observer already recorded the result under the same lock.
    except OSError:
        warn(f"Cleanup write unconfirmed. Inspect --reconcile --attempt {data['attempt']}.")


def requested(data):
    if data is not None:
        try:
            attempts.save(data, "done", cleanup_requested=True)
        except OSError:
            warn(f"Cleanup request write unconfirmed. Inspect --reconcile --attempt {data['attempt']}.")


# The background form of the wait commands of the work prompt, for the harness of the new coordinator only. A shell
# that ends directly after `&` loses the wait: the watcher checks at its start that it descends from the terminal, and
# that check can take up to 15 s. The Pi form waits for the first line of the watcher (watch_task), not for a time.
WAIT_FORMS = {
    "pi": (" Skip the --handoff commands only if the first line of herdr_collect says 'Inherited waits: automatic'."
           " Run each other command once as " + PI_WAIT_FORM + " with a separate log: the shell stays until the wait"
           " writes its first line (its start after the check of its terminal, or a refusal), at most 30 s. An empty"
           " log is no start: collect and check the task."
           " Shell waits do not wake Pi: collect at the next ledger check, and if the ledger gives no time, check each"
           " log for completion and collect again."),
    "claude": " Run each command once with the Bash tool and run_in_background: true, with no nohup and no &.",
    "agy": (" Run each command once as one background run_command call with BypassSandbox true, the absolute path,"
            " no shell variable and no chain."),
}


def second_prompt(path, record_file, me, attempt, question=False, kept=False, notes=(), waits=None, held=None,
                  unread=(), open_now=None, harness="pi", goal=None):
    extra = (f" The handoff file now also has the section \"{QUESTION_SECTION[3:]}\": that question is yours."
             if question else "")
    if notes:
        old = f"Leave retired pane {me} open. Inspect it without resuming the old agent."
    elif kept:
        old = (f"The previous coordinator pane {me} closes a few seconds after work delivery, and the commands in "
               f"\"{JOBS_SECTION[3:]}\" of the handoff file go on without it, each in a session of its own: read "
               "their output files, stop a PID that you do not want, and start each new long command in a worker pane.")
    else:
        old = f"The handoff requests closure of the previous coordinator pane {me} after work delivery."
    note = f" Recovery notes: {'; '.join(notes)}." if notes else ""
    resume = ""
    if (waits and waits.get("wait_error")) or unread:
        rows = f" (cannot check {', '.join(unread)})" if unread else ""
        resume = f" The list of open waits may be incomplete{rows}. Check the task ledger before continuing."
    watch = shlex.quote(os.path.join(HERE, "watch.py"))
    commands = []
    held = held or {}
    ended = []
    for wait in (waits or {}).get("open_waits", []):
        if wait["key"] in held or (open_now is not None and row_name(wait["key"]) in unread):
            continue  # a held row gets its own line, and a row named as unreadable gets no command
        if open_now is None or wait["key"] in open_now:
            commands.append(attempts.wait_command(wait["key"], waits["space"]))
        else:
            ended.append(wait["key"])  # The final read no longer gives this wait: its command would refuse.
    if ended:
        resume += (f" The recorded waits of the tasks {', '.join(ended)} changed or ended after the handoff snapshot. "
                   "Collect the ledger for them.")
    for key, task in held.items():
        pane, result = task.get("pane"), task.get("result")
        shown = f"{task.get('name') or pane} ({key})"
        unsent = task.get("state") == "blocked" and task.get("send") == "not_sent"
        if task.get("send") == "requested" or unsent:
            # No sender claimed it, and after the retirement none can: the text never went in.
            resume += f" Nothing was sent for {shown}." + (
                " Collect the ledger and follow the decision of this task before you send it again as a new task."
                if unsent else " You may send this task again as a new task.")
            prompt_file = (task.get("files") or {}).get("prompt")
            if isinstance(prompt_file, str) and os.path.isabs(prompt_file):
                resume += f" Its prompt is in {shlex.quote(prompt_file)}."
            continue
        resume += (f" Send unconfirmed for {shown}. Send nothing. Read the task pane first with "
                   f"hc read {shlex.quote(str(pane))}.")
        if isinstance(pane, str) and isinstance(result, str) and os.path.isabs(result):
            left = max(60, int(task["deadline"] - time.time()))
            commands.append(f"python3 {watch} --pane {shlex.quote(pane)} --file {shlex.quote(result)} --timeout {left}")
        else:
            resume += " Inspect the task and its pane without sending input."
    if harness == "pi":
        resume += " Call herdr_collect now if available, even without waits."
    if commands:
        resume += (WAIT_FORMS[harness]
                   + " Collect the ledger after each wait. Send no prompt to the panes of these commands."
                   " A command after a wait in the old shell can stop with it or run later: check its output and never"
                   " replay the shell command.\n"
                   + "\n".join(commands))
    reconcile = shlex.quote(os.path.join(HERE, "handoff.py"))
    return (f"Request {attempt}. The handoff is recorded in {record_file}. {old} "
            f"Check the final cleanup state with python3 {reconcile} --reconcile --attempt {attempt}. "
            f"Continue the work of the handoff file {path}.{goal_carry.prompt_line(goal)}{extra}{note}{resume}")


def carry_goal(on_core, data, harness, agent):
    """Give the open goal of the owner for the space to the new coordinator, right after the commit (goal_carry). Only a
    Herdr app space has such a goal. A fault prints one warning line and never stops the handoff. The result goes into
    the attempt, without the text: the next save of it writes that (goal_note)."""
    if not on_core:
        return None
    me, pane = data["old"]["pane"], data["candidate"]["pane"]
    try:
        goal, data["goal"] = goal_carry.carry(data["space"], me, pane, harness, agent[0] if agent else None, data["sid"])
        return goal
    except Exception as exc:  # noqa: BLE001 - the goal never stops a handoff
        data["goal"] = "failed"
        print(f"warning: the goal of the space did not go to {pane} ({type(exc).__name__}: {exc}); "
              "the owner can set it there again.", flush=True)
        return None


def send_second(pane, prompt, harness, sid, pin, before_repeat):
    """Send the work prompt. Even a timeout needs a matching transcript receipt.

    Only NOT_DELIVERED, the sure no of ask.py, permits one more send of the same request. `before_repeat` saves that
    decision first and raises when it cannot: then nothing more goes out. The second run of ask.py checks the same proof
    again before it types. No result of it permits a third send."""
    code, detail = ask(pane, prompt, SEND_SECONDS, harness, sid, pin)
    if code == NOT_DELIVERED:
        print(f"work prompt {detail}; sending it one more time", flush=True)
        before_repeat()
        code, detail = ask(pane, prompt, SEND_SECONDS, harness, sid, pin)
        detail = f"second send: {detail}" if code != 0 else detail
    if code != 0:
        return False, f"{detail}; acceptance transcript: {pin[0]}"
    return True, detail


def remove_when_finished(address, space, seconds=REMOVE_SECONDS, pause=1.0, created_ms=None, pid=None,
                         allowed_roles=(RETIRED_ROLE, "coordinator"), remove=True):
    """The only removal path. Confirm the generation even after exit, and absence after a successful rm."""
    end = time.monotonic() + seconds
    while True:
        state, term = core_get(address)
        if state == "not_found":
            return "removed"
        if state == "ok":
            if not verify_old_terminal(term, address, space, pid, created_ms, allowed_roles):
                return "failed"
            if term.get("state") == "finished":
                if not remove:
                    return "finished"
                code, reply, _ = hc("rm", address, "--json", timeout=20)
                if code or core_error_kind(reply):
                    return "failed"
                return "removed" if core_get(address)[0] == "not_found" else "failed"
            if term.get("state") != "live":
                return "failed"
        remaining = end - time.monotonic()
        if remaining <= 0:
            return "live" if state == "ok" else "failed"
        time.sleep(min(pause, remaining))


def clear_retirement(me, key):
    """Clear only this handoff's Herdr 1 exclusion, after rollback or verified absence."""
    path = retired_path(me)
    try:
        with open(path, "rb") as f:
            if json.load(f) != key:
                return False
        os.unlink(path)
        attempts.sync_dir(os.path.dirname(path))
        return True
    except FileNotFoundError:
        return True
    except (ValueError, OSError):
        return False


def observe_removal(file, key, space, address, adoption_deadline=None):
    data = attempts.read_attempt(file, key)
    if adoption_deadline is not None:
        # The successor holds its handoff lock until it knows whether it attempted a close. A refused
        # guard leaves no work for this observer. A later cleanup has its own deadline and observer.
        path = record_path(data["candidate"]["pane"]) + ".handoff-lock"
        with open(path, "rb") as lock:
            lock_journal(lock, path, wait=CLOSE_SECONDS)
            data = attempts.read_attempt(file, key)
            if str(data.get("cleanup_deadline")) != adoption_deadline or data.get("cleanup_requested") is False:
                return
    old = data["old"]
    if (old["pane"] != address or data["space"] != space or attempts.journal(data) not in (
            ("recorded", "delivered", "committed"), ("recorded", "adopted", "committed"))):
        return
    seconds = max(0, data["cleanup_deadline"] - time.time())
    if data["backend"] == "core":
        result = remove_when_finished(address, space, seconds=seconds, created_ms=old["created_ms"],
                                      pid=old["pid"], allowed_roles=(RETIRED_ROLE,))
        record_cleanup(data, "failed" if result == "live" else result)
        return
    end = time.monotonic() + seconds
    while True:
        code, reply, _ = herdr("pane", "get", address, timeout=15)
        if error_code(reply) == "pane_not_found":
            clear_retirement(address, key)
            record_cleanup(data, "removed")
            return
        pane = ((reply or {}).get("result") or {}).get("pane") or {}
        if (not code and (pane.get("pane_id") != address or pane.get("workspace_id") != space)
                or time.monotonic() >= end):
            record_cleanup(data, "failed")
            return
        time.sleep(1)


# A new session alone can still die with the caller's process tree. Detach before requesting closure.
DETACH = ("import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True, "
          "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")


def start_removal(data):
    """Start the observer outside the process tree of this command."""
    code = f"import sys; sys.path.insert(0, {HERE!r}); import handoff; handoff.observe_removal(*sys.argv[1:])"
    cmd = [sys.executable, "-c", DETACH, sys.executable, "-B", "-c", code,
           data["handoff_file"], data["attempt"], data["space"], data["old"]["pane"]]
    if data.get("outcome") == "unknown":  # The successor is closing an adopted handoff.
        cmd.append(str(data["cleanup_deadline"]))
    try:
        mid = subprocess.Popen(cmd, cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    try:
        return mid.wait(timeout=10) == 0
    except (OSError, subprocess.SubprocessError):
        try:
            mid.kill()
            mid.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
        return False


def launched_process(pane):
    """[pid, start] of the harness in the Herdr 1 pane, also when it is stopped. None when the lookup gives no process:
    that never means the same process."""
    try:
        info = attempts.herdr_agent(pane, running=False)
        return [info["pid"], info["start"]] if info["pid"] else None
    except attempts.BAD_DATA:
        return None


def holds_process(pane, process):
    """True with proof that the Herdr 1 pane still has `process` (launched_process): it is the harness there, or it is
    stopped below the shell of the pane, and that shell is in front. A failed lookup is no proof."""
    if not process:
        return False
    if launched_process(pane) == process:
        return True
    info, _ = _common.herdr1_processes(pane)  # A stopped agent leaves the foreground: Herdr shows only the shell then.
    shell = info.get("shell_pid")
    return bool(shell and info.get("foreground_process_group_id") == shell and _common.descends_from(shell, process[0])
                and _common.process_start(process[0]) == process[1])


def rollback(found, workspace, me, pane, name, started, attempt=None, launched=None):
    """Close only this uncommitted candidate. A name, a stale record or a role label alone is insufficient.

    `launched`: after a good start on Herdr 1, a list with the launched process (or None when it is unknown). The pane
    then closes only with proof that it still has that process. After a failed start `launched` is None, so only the
    pane and its record count. The driver holds it: a failed write of the attempt cannot hide a good start."""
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
    if launched and not holds_process(pane, launched[0]):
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


def restore_previous(found, me, workspace, old, saved, key):
    """Called only without an ownership commitment (none yet, or withdrawn), after verified candidate closure. On Herdr 1
    the candidate can also stay open: with no commitment, `authorization` gives that pane no work."""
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
    if found["backend"] == "core" or read_record(me) != saved:  # On Herdr 1 take_back can have written it already.
        try:
            write_record(me, saved)
        except OSError:
            return False
    if read_record(me) != saved:
        return False
    if found["backend"] != "core":
        return clear_retirement(me, key)
    return set_role(me, workspace, old, RETIRED_ROLE, "coordinator")


def close_previous(found, me, workspace, pane, agent=None, can_stop=False, retired_label_ok=False, *,
                   outcome, transfer=None, guard_adoption=None):
    """The sender closes after a receipt. The successor closes only after a fresh adoption check.

    When the close fails on a verified terminal-root agent whose identity still matches, stop the agent and start a
    verified close-retry watchdog; report actual stop and watchdog readiness honestly."""
    if outcome != b"D" and not guard_adoption:
        fail(f"No work delivery result. Leave {me} open; inspect {pane}.", EXIT["send_failed"])
    core = found["backend"] == "core"
    old = found.get("record") or {}
    old_pid = old.get("pid")
    old_created_ms = old.get("created_ms")
    allowed = (RETIRED_ROLE,) if retired_label_ok else (RETIRED_ROLE, "coordinator")
    if transfer and not start_removal(transfer):
        if not guard_adoption:
            record_cleanup(transfer, "failed")
        fail("Cannot start the cleanup observer. No close requested.", EXIT["close_failed"])
    acknowledged = False
    detail = "could not verify the original pane"
    identity_changed = False
    # The detached observer verifies the end and writes the cleanup row. The driver writes `failed` only when a read
    # shows another terminal at the address: a read error, an app or record change, or a live terminal leaves the
    # row to the observer, so a later verified removal is never dropped as a duplicate.
    other_terminal = False
    for attempt in range(3):  # at most two close requests; the last read reconciles an uncertain receipt
        if core:
            state, term = core_get(me)
            if state == "not_found":
                return "removed"
            if state == "ok":
                if term.get("state") == "finished" and verify_old_terminal(
                        term, me, workspace, old_pid, old_created_ms, allowed):
                    return "finished"  # The detached observer checks removal separately.
                if (term.get("state") != "live"
                        or not verify_old_terminal(term, me, workspace, old_pid, old_created_ms,
                                                   allowed_roles=allowed)):
                    identity_changed = other_terminal = True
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
                if transfer:
                    clear_retirement(me, transfer["attempt"])
                    record_cleanup(transfer, "removed")
                return "removed"
            except OSError as exc:
                identity_changed = True
                detail = str(exc)
                break
        if core and (live_app(term) != live_app(old) or not record_absent(me)):
            identity_changed = True
            detail = "caller app, identity or local record changed"
            break
        if acknowledged:
            fail(f"Close requested for {me}, but it is still live. Check cleanup with --reconcile.", EXIT["close_failed"])
        if attempt == 2:
            break
        # A retry takes a new lock and repeats the checks. Release it before any cleanup append.
        with guard_adoption() if guard_adoption else nullcontext():
            if core:
                code, data, detail = hc("kill", me, "--json", timeout=30)
                err = core_error_kind(data)
            else:
                code, data, detail = herdr("pane", "close", me, timeout=30)
                err = error_code(data)
        if (not code and not err) or err in ("pane_not_found", "not_found"):
            acknowledged = True
            requested(transfer)  # The next read, not this acknowledgment, decides closure.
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
        ref = [transfer["handoff_file"], transfer["attempt"]] if transfer else None
        watch = start_watchdog(me, workspace, old_created_ms, old_pid, agent, live_app(old), ref) if retry_safe else None
        if watch and not (matches_role(me, workspace, old, RETIRED_ROLE) and record_absent(me)):
            abort_watchdog(watch)
            watch = None
        if watch and release_watchdog(watch, outcome):
            requested(transfer)
            retry = " A detached watchdog accepted the close retry."
        else:
            retry = f" Automatic retry unconfirmed. Inspect {me} before a manual close."
    elif other_terminal:
        record_cleanup(transfer, "failed")
    fail(f"could not confirm closure of old pane {me}: {detail[:200]}. Only {pane} owns the work."
         f"{stop_note}{retry} Stop here.", EXIT["close_failed"])


def open_waits(space, keys):
    """The keys whose task still has an open wait. A task that ended or was collected needs no wait."""
    tasks = ledger_read(space)["tasks"]
    return {key for key in keys if handoff_wait(tasks.get(key) or {})}


def followed_waits(space, address):
    """The task keys that a live `watch.py --task <key> --wait-only --handoff` of the terminal `address` follows. Only
    the watch.py of this skill counts, run by the Python of this process, also with Python flags before the script. The
    environment names the terminal: a wait of Pi can live on without its shell, below no pane."""
    mac = sys.platform == "darwin"
    interpreter = (mac_launch if mac else linux_launch)(os.getpid())
    pids = mac_process_list()[0] if mac else [int(name) for name in os.listdir("/proc") if name.isdigit()]
    found = set()
    for pid in pids:
        try:
            path, argv = (mac_launch if mac else linux_launch)(pid) or (None, ())
            while len(argv) > 1 and re.fullmatch(r"-[BEIOPSqsuv]+", argv[1]):  # Python flags that take no value
                argv = argv[:1] + argv[2:]
            if (not interpreter or path != interpreter[0] or runs_skill_script(pid, argv) != "watch.py"
                    or not {"--wait-only", "--handoff"} <= set(argv)):
                continue
            if (argv[argv.index("--space") + 1] == space
                    and f"HC_TERMINAL_ID={address}" in ((mac_environ if mac else linux_environ)(pid) or ())):
                found.add(argv[argv.index("--task") + 1])
        except (OSError, ValueError, IndexError):
            continue  # An ended process, or no wait with these arguments.
    return found


def adoption_scan(data, successor, keys):
    """Why the old pane must stay open: a job that is no open wait of the task ledger, or an open wait that the
    successor does not follow yet. "" when neither exists. Each doubt is a reason. This reads only.

    `successor`: its live terminal. After the commit it holds the authority over each wait that the old coordinator
    held, also one that the old coordinator inherited, so the scan asks for that authority (task_authority)."""
    old, space = data["old"], data["space"]
    agent = data.get("agent")
    if sys.platform.startswith("linux"):
        live_agent = agent_process(old["pid"], agent[0] if agent else old["pid"])
        if agent and list(live_agent or ()) != agent:
            return f"Cannot verify the agent of {old['pane']}."
        agent = live_agent
    coverage, jobs, _ = scan_jobs(agent, old["pid"], data.get("old_harness"), retired=True, authority=(space, successor))
    if coverage not in ("no_jobs", "jobs_found") or remaining_jobs(jobs):
        return f"Cannot rule out running jobs in {old['pane']}."
    try:
        missing = open_waits(space, keys)
        if missing:
            missing -= followed_waits(space, successor["address"])
        if missing:  # A wait can end between the two reads.
            missing = open_waits(space, missing)
    except (LedgerError, OSError, ValueError, subprocess.SubprocessError):
        return "Cannot check the open waits."
    if missing:
        return f"No wait of the successor follows the tasks {', '.join(sorted(missing))}: start their open_waits commands."
    return ""


def adopt(key, found, me, space, harness, saved, caller):
    """Acknowledge the committed work without inventing a receipt or replaying a prompt. Hold the caller's lock."""
    try:
        data = attempts.read_attempt(saved["handoff_file"], key)
        old, new = data["old"], data["candidate"]
        previous = old["pane"]
        original = dict(old, status={"app": old["app"]})
        if (not attempts.adoption_generations(data) or data["backend"] != found["backend"]
                or data["space"] != space or data["harness"] != harness or new["pane"] != me
                or data["phase"] != "done" or data["outcome"] != "unknown"
                or (data.get("socket") and data["socket"] != attempts.core_socket())):
            raise ValueError
        acceptance, outcome, commitment, row = attempts.journal_details(data)
        if (acceptance, commitment) != ("recorded", "committed") or not attempts.can_adopt(data, outcome):
            raise ValueError
        tasks = attempts.recovery_tasks(data, row)
        waits = attempts.open_wait_keys(data, row)
    except attempts.BAD_DATA:
        fail("Only the committed successor can adopt a completed unknown send. Check --reconcile.", EXIT["usage"])

    def check_jobs_and_successor():
        reason = adoption_scan(data, verify_caller(True, me, space, caller, saved), waits)
        if reason:
            fail(f"{reason} Leave {previous} open.", EXIT["close_failed"])
        live = verify_caller(True, me, space, caller, saved)
        if attempts.candidate(data, me, new["name"], live, committed=True) != new:
            raise ValueError

    def check_retired():
        live = verify_caller(True, previous, space, original, None, retired=True, excluded=True)
        if not attempts.has_generation(live) or live["status"]["state"] not in ("idle", "done"):
            fail(f"Check {previous} for work or questions. Leave it open.", EXIT["close_failed"])

    journal = attempts.journal_path(data["handoff_file"])

    def check_records(expected):
        fresh = attempts.read_attempt(data["handoff_file"], key)
        if (fresh != data or fresh.get("cleanup_requested") is not data.get("cleanup_requested")
                or attempts.journal_details(fresh) != ("recorded", expected, "committed", row)):
            raise ValueError
        with journal.open("rb") as stream:
            if key in attempts.cleanup_rows(stream):
                raise ValueError
        hold = attempts.adoption_hold(fresh)
        if hold:
            fail(f"{hold} Leave {previous} open.", EXIT["close_failed"])

    def verify(expected, lock=None):
        # The process scan and backend calls can block. Read the local evidence after them.
        check_jobs_and_successor()
        check_records(expected)
        if lock is not None and not os.path.samestat(os.fstat(lock.fileno()), journal.stat()):
            raise ValueError
        check_retired()  # Last read before the append or the address-only kill.

    dispatched = False

    @contextmanager
    def guard_close():
        nonlocal dispatched
        with journal.open("rb") as lock:
            lock_journal(lock, journal)
            # A job can start or the successor can change while we check the retired terminal.
            check_jobs_and_successor()
            check_retired()
            verify("adopted", lock)
            dispatched = True  # Even a lost response rules out another invocation.
            yield

    try:
        if outcome == "unknown":
            record_handoff(data["handoff_file"], previous, me, new["name"], "adopted", attempt=key,
                           verify=lambda: verify("unknown"))
        else:
            with journal.open("rb") as lock:
                lock_journal(lock, journal)
                verify("adopted", lock)
        # Give each observer a distinct deadline, even if the wall clock steps back between attempts.
        deadline = max(time.time() + CLOSE_SECONDS, math.nextafter(data.get("cleanup_deadline", 0), math.inf))
        try:
            check_records("adopted")  # Do not overwrite an attempt that changed during the journal sync.
            # Clear proof of non-dispatch durably before starting the observer or attempting a close.
            attempts.save(data, "done", cleanup_deadline=deadline, cleanup_requested=None)
            note = attempts.goal_note(data)
            print(json.dumps(dict(attempt=key, outcome="adopted", **tasks, **({"goal": note} if note else {}))), flush=True)
            close_previous(dict(found, record=original), previous, space, me, retired_label_ok=True,
                           outcome=None, transfer=data, guard_adoption=guard_close)
        except (SystemExit, *attempts.BAD_DATA):
            if not dispatched:
                fresh = attempts.read_attempt(data["handoff_file"], key)
                if fresh == data and fresh.get("cleanup_requested") is data.get("cleanup_requested"):
                    attempts.save(fresh, "done", cleanup_deadline=deadline, cleanup_requested=False)
            raise
    except attempts.BAD_DATA:
        fail(f"Cannot verify adoption or closure. Inspect --reconcile --attempt {key}. Never resend.", EXIT["close_failed"])


def main():
    if "--reconcile" in sys.argv[1:]:
        args = sys.argv[1:]
        args.remove("--reconcile")
        try:
            if len(args) != 2:
                raise ValueError
            attempts.reconcile(*args, adoption_scan)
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
    adopting = sys.argv[1:3] == ["--adopt", "--attempt"] and len(sys.argv) == 4
    if not adopting:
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
        if adopting:
            return adopt(sys.argv[3], found, *caller)
        committed = []
        try:
            transfer(opts, found, *caller, committed)
        except BaseException as exc:
            note = attempts.goal_note(committed[0]) if committed and getattr(exc, "code", 1) else ""
            if note:
                print(note, flush=True)
            raise


def table_harness(model):
    """The harness of the row of a model table name in --model, else None (an exact model ID or no table file). A table
    that is not valid exits with usage (owner_table)."""
    return model_table.harness_of(owner_table(), model) if model else None


def owner_target(opts, own_harness, app):
    """(the options of the launch, the coordinator rows of roles_section: one or none) after the check of the
    target against the coordinator choice of the owner in force. It changes nothing; a refusal exits with usage.

    With no choice in force, the options stay as they are, and only a target with the words of the owner gives a row.
    With a choice, spawn.check_role_models compares the resolved launches as for a task role, and
    spawn.check_table_account refuses a bad account. A target with no value takes the choice as it is, also its harness
    and account. The row keeps a name of the model table as a name, so a choice that follows the active account goes on
    following it. The row holds only what the call or the older choice gave: a level of models.json stays out, and a
    model of models.json or of the harness gives no row."""
    import spawn  # the sources, the resolution and the check of the task roles; spawn.py does not import this module
    asked = {key: opts[key] for key in ("harness", "account", "model", "thinking")}
    given, word = dict(asked), opts["target_word"] if any(asked.values()) else None
    opts = dict(opts, target_word=word)
    err, table, source, choice = io.StringIO(), owner_table(), None, {}
    saved, spawn.TABLE = spawn.TABLE, table
    try:
        with redirect_stderr(err):
            source = spawn.role_models_in_force(app, coordinator=True)
            if not source and not word:
                return opts, []
            raw = source["roles"]["coordinator"] if source else {}
            choice = model_table.normalize_inputs(table, raw) if source else {}
            if not (asked["harness"] or asked["account"] or asked["model"]):
                asked.update(harness=choice.get("harness"), account=raw.get("account"))  # None: the active account
            asked["harness"] = asked["harness"] or model_table.harness_of(table, asked["model"]) or own_harness
            with open(os.path.join(os.path.dirname(HERE), "roles.json"), encoding="utf-8") as f:
                cfg = json.load(f)
            request = spawn.apply_table(dict(asked, role="coordinator", owner_word=word, interactive=False))
            r, _ = spawn.check_role_models(request, cfg, app, source=source)
            spawn.check_table_account(r, given["account"] is not None)
            named = (request if asked["model"] else r).get("table")
            taken = r["model_source"].startswith("role models")  # the older choice gives the model
            if not asked["account"] and taken:
                asked["account"] = raw.get("account")
            asked.update(model=named["row"] if named else r["model"], thinking=r["thinking"])
            # spawn.py gives the warning again for a table name, but not for an exact model ID: transfer prints that one.
            opts["account_warning"] = None if named else r.get("warning")
            row = None
            if not word:
                row = ("coordinator", choice["harness"], raw["model"], raw.get("thinking"), raw.get("account"))
            elif given["model"] or taken:
                level = request["thinking"] or (choice.get("thinking") if taken else None)
                row = ("coordinator", asked["harness"], asked["model"], level, asked["account"])
            if row and "coordinator" not in (spawn.section_roles(roles_section([row])) or {}):
                spawn.fail(f"the handoff file cannot hold the coordinator choice {row[1:]}. Nothing was started.")
    except SystemExit:
        cause = err.getvalue().strip().removeprefix("error: ")
        if source:
            cause = (f"{cause.rstrip('.')}. The coordinator choice of the owner in force is `{spawn.shown_inputs(choice)}` (source: "
                      f"{source['kind']}, {source['where']}). "
                      + ("Leave --harness, --account, --model and --thinking out to take it. " if any(given.values()) else "")
                      + "Another target needs the words of the owner that choose it: --owner-word \"<the words>\", or "
                      "--target-word \"<the words>\" in a call with --allow-jobs. Nothing was started.")
        fail(cause, EXIT["usage"])
    finally:
        spawn.TABLE = saved
    return dict(opts, **(asked if source else {})), [row] if row else []


def launch_target(opts, own_harness, app, me):
    """(the options of the launch, the coordinator rows, the harness of the new coordinator): owner_target, then the
    checks of the harness and the account. It changes nothing; a refusal exits with usage."""
    opts, coordinator = owner_target(opts, own_harness, app)
    # Each --model loads the table here, also with --harness: a table that is not valid exits with usage before a wait
    # for jobs and before the file changes (parse_roles does the same for --roles).
    row_harness = table_harness(opts["model"])
    harness = opts["harness"] or row_harness or own_harness
    if harness not in HARNESSES:
        fail(f"cannot tell the harness of pane {me} ({harness}); give --harness claude, pi or agy",
             EXIT["usage"])
    if harness not in _common.EDITION_HARNESSES:
        fail(f"the new coordinator would run {harness}, which is not part of this kit edition; it starts: "
             f"{', '.join(_common.EDITION_HARNESSES)}. Give --harness pi. Nothing started.", EXIT["usage"])
    if opts["account"] and harness != "claude" and row_harness != harness:
        fail(f"--account applies only to the harness claude or to a name of the model table in --model, and pane {me} "
             f"runs {harness}; give --harness claude", EXIT["usage"])
    return opts, coordinator, harness


def check_target_trust(opts, harness, cwd):
    """Refuse (exit usage) a claude target whose start folder Claude Code does not trust, with the line of spawn.py. It
    changes nothing. spawn.py checks again at the launch, and it names each other cause that stops the resolution."""
    if harness != "claude":
        return
    import spawn  # spawn.py does not import this module
    saved, spawn.TABLE = spawn.TABLE, owner_table()
    try:
        with open(os.path.join(os.path.dirname(HERE), "roles.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        with redirect_stderr(io.StringIO()):
            r = spawn.resolve(spawn.apply_table(dict(opts, harness=harness, role="coordinator", interactive=False)), cfg)
    except SystemExit:
        return
    finally:
        spawn.TABLE = saved
    spawn.check_folder_trust(r, cwd)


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
    """The successor is still waiting for work. Keep the record tagged until the core label is gone.

    The successor can write handoff_committed into its record at any time (handoff_refusal): the compares leave that
    field out, and it goes with the tag."""
    def same(a, b):
        return {k: v for k, v in a.items() if k != "handoff_committed"} == (
            {k: v for k, v in b.items() if k != "handoff_committed"} if isinstance(b, dict) else b)
    try:
        record = read_record(pane)
        target = candidate_target(data, pane)
        if (not record or record.get("handoff_attempt") != data["attempt"]
                or attempts.candidate(data, pane, name, target) != data["candidate"]
                or attempts.journal(data)[2] != "committed" or not same(record, read_record(pane))):
            raise ValueError
        if data["backend"] == "core" and "skill.handoff" in target["labels"]:
            code, reply, _ = hc("label", pane, "skill.handoff=", timeout=20)
            if code or core_error_kind(reply):
                raise OSError
            target = candidate_target(data, pane)
            if (attempts.candidate(data, pane, name, target) != data["candidate"]
                    or "skill.handoff" in target["labels"] or not same(record, read_record(pane))):
                raise ValueError
        del record["handoff_attempt"]
        record.pop("handoff_committed", None)
        write_record(pane, record)
    except attempts.BAD_DATA:
        warn(f"Cleanup: cannot confirm removal of the handoff tag on {pane}. "
             f"Keep the attempt and journal. Inspect --reconcile --attempt {data['attempt']}.")


def refuse_constant(text):
    """For json.loads: NaN and Infinity are no JSON, and the new label cannot hold them."""
    raise ValueError(f"{text} is not JSON")


def label_predecessors(data, pane):
    """Name the coordinators before the new one in the label `skill.before` of its terminal: the old coordinator, then
    the entries of its own label. Only after the commit, so a rollback never has a label to take away. The old terminal
    still lives here. A fault prints one warning line and never stops the handoff."""
    try:
        old = data["old"]
        state, term = core_get(old["pane"], timeout=BEFORE_SECONDS)
        if state != "ok" or term.get("created_ms") != old["created_ms"]:
            raise ValueError(f"cannot read {old['pane']} as the old terminal")
        try:
            earlier = json.loads((term.get("labels") or {}).get(BEFORE_LABEL) or "[]",
                                 parse_constant=refuse_constant)
        except (TypeError, ValueError):
            earlier = []
        if not isinstance(earlier, list) or not all(isinstance(entry, dict) for entry in earlier):
            earlier = []
        chat = (term.get("records") or {}).get("desktop-chat") or {}
        entry = {"address": old["pane"], "created_ms": old["created_ms"], "name": term.get("name") or "",
                 "app": chat.get("app") or "", "session": chat.get("title") or "", "file": chat.get("msg") or "",
                 "until_ms": int(time.time() * 1000)}
        value = json.dumps([entry, *earlier][:BEFORE_MAX], separators=(",", ":"), allow_nan=False)
        code, reply, _ = hc("label", pane, f"{BEFORE_LABEL}={value}", timeout=BEFORE_SECONDS)
        if code or core_error_kind(reply):
            raise OSError(f"hc label: exit {code}")
    except Exception as exc:  # noqa: BLE001 - the label never stops a handoff
        warn(f"warning: cannot confirm the label {BEFORE_LABEL} on {pane} ({type(exc).__name__}: {exc}).")


def transfer(opts, found, me, workspace, own_harness, saved, old_record, if_open=None):
    """`if_open` gets the attempt after its commit: the caller prints its goal note when the old pane can stay open."""
    if_open = [] if if_open is None else if_open
    on_core = found["backend"] == "core"
    old_pid = old_record.get("pid")
    old_created_ms = old_record.get("created_ms")
    path, text = check_file(opts["file"])
    # The options as the call gave them: the check runs again after the waits, on the choice and the table of then.
    asked, target_app = opts, dict(old_record, address=me) if on_core else None
    opts, coordinator, harness = launch_target(asked, own_harness, target_app, me)
    check_target_trust(opts, harness, start_folder(found, me))

    # On herdr-core: inspect long commands of the own agent. Unsupported shell-parent sessions, gated outputs, or
    # failed watchdog preparation fall back to the bounded pre-transfer wait gate before spawning anything.
    agent = agent_process(old_pid) if on_core and sys.platform != "darwin" else None
    can_stop = can_stop_agent(agent, old_pid) if on_core else False
    jobs = []
    if on_core:
        coverage, jobs, detail = scan_jobs(agent, old_pid, own_harness,
                                           authority=(workspace, dict(old_record, address=me)))
        if coverage in ("unknown", "unsupported"):
            if opts["allow_unknown"]:
                print(f"Warning: {detail}. The owner allows the handoff without job protection. "
                      f"Owner word: {opts['owner_word'].strip()}", flush=True)
            else:
                retry = (' Only if the owner accepts that unseen jobs can end with the pane, retry with '
                         '--allow-jobs unknown --owner-word "<the words>". ' + KEEP_TARGET if sys.platform == "darwin" else "")
                fail(f"job scan {coverage}: {detail}. Nothing started." + retry, EXIT["jobs_running"])
        elif opts["allow_unknown"]:
            fail("--allow-jobs unknown applies only when the macOS job scan fails. Nothing started.", EXIT["usage"])
    elif opts["allow_unknown"]:
        fail("--allow-jobs unknown requires a terminal of the Herdr app.", EXIT["usage"])
    # --allow-jobs: only a command that a wait gate lists. Each job when the agent cannot stop; else each job with the
    # plan `gate`, and a job with the plan `free` (it goes on without the pane) only when the watchdog is not ready: a
    # ready watchdog keeps it after the handoff.
    unknown = sorted(opts["allow_jobs"] - {j["pid"] for j in jobs}) if on_core else []
    if unknown:
        fail(f"--allow-jobs names PID {', '.join(map(str, unknown))}, which the job scan does not list. Nothing "
             "started.", EXIT["usage"])
    free = [j for j in jobs if can_stop and j.get("plan") == "free"]
    gated = allowed_jobs([j for j in jobs if j not in free], opts)
    if gated:
        wait_gate(gated, opts["job_wait"])
    jobs = remaining_jobs(free)

    key = uuid.uuid4().hex
    watch = None
    if on_core and jobs:
        watch = start_watchdog(me, workspace, old_created_ms, old_pid, agent, live_app(old_record), [path, key], jobs=jobs,
                               limit=opts["job_limit"], timeout=opts["timeout"] + max(LAUNCH_SECONDS["core"].values()))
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
    retirement_attempted = excluded = appended = False
    pane, name, code = None, None, None
    launched = None  # Herdr 1, after a good start: [the launched process, or None when it is unknown] (rollback)
    data = None

    def undo():
        """Close the candidate and give the old coordinator its work back. Only without a commitment."""
        closed = rollback(found, workspace, me, pane, name, started, data, launched) if pane else None
        if pane:
            candidate = f"{pane} ({name})" if name else pane
            if not closed and on_core:
                print(f"Warning: cannot verify rollback. Candidate {candidate} may still be open. "
                      f"Inspect it, pane {me} and the journal. Do not retry.", flush=True)
            elif not closed:
                print(f"Candidate {candidate} stays open: no proof that it still has the process that was started. "
                      "It owns no work. Inspect it before you close it.", flush=True)
            if closed or not on_core:
                back = excluded
                if retirement_attempted and not excluded:
                    # The core may have applied the label before a timeout. Check before reporting recovery.
                    back = not read_record(me) or not matches_role(me, workspace, old_record, "coordinator")
                if back and not restore_previous(found, me, workspace, old_record, saved, key):
                    print(f"Handoff undone; cannot confirm restoration of {me}. Inspect its record and label."
                          + ("" if on_core else f" Next: --reconcile --attempt {key}."), flush=True)
                elif on_core:
                    print(f"Rolled back candidate {pane}. Check {me} before continuing.", flush=True)
                else:
                    print(f"{f'Rolled back candidate {pane}. ' if closed else ''}{me} has the work again. "
                          "Continue there, or start a new handoff.", flush=True)
        if appended and (not pane or closed or not on_core):
            restore_file(path, text)  # no new coordinator: the old one keeps the work and its role models

    try:
        lines = core_open_panes(workspace, me) if on_core else open_panes(workspace, me)
        opts, coordinator, harness = launch_target(asked, own_harness, target_app, me)
        check_target_trust(opts, harness, start_folder(found, me))
        if opts["target_word"] and not coordinator:
            print("the handoff file carries no coordinator choice: the words of the owner name no model, so the model "
                  "comes from models.json or the harness.", flush=True)
        if opts.get("account_warning"):
            print(f"warning: {opts['account_warning']}", flush=True)
        sid = uuid.uuid4().hex if harness == "pi" else None
        data = attempts.begin(path, found["backend"], workspace, me, old_record, harness, sid, started, key)
        append_panes(path, text, lines, coordinator + opts.get("role_models", []),
                     jobs_section(path, me, jobs, opts["job_limit"]), free_review.state_on(saved, bind=False))
        appended = True
        attempts.save(data, "launch")
        print(f"attempt {data['attempt']}: launch", flush=True)
        launch_opts = dict(opts, backend=found["backend"], attempt=data["attempt"])
        pane, name, code = spawn(launch_opts, harness, start_folder(found, me), path, sid)
        if pane and not code and not on_core:
            launched = [None]  # The start is a fact before the lookup, also when that is interrupted.
            launched[0] = launched_process(pane)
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
        if not on_core:
            attempts.save(data, "candidate", process=launched[0])
        print(f"acceptance: waiting up to {opts['timeout']} seconds", flush=True)
        code, pin = ask(pane, start_prompt(path, me, key), opts["timeout"], harness, sid)
        if code != 0:
            fail(f"no fresh {MARKER} from {pane} {name} ({pin})", EXIT["not_accepted"])
        attempts.save(data, "accepted", pin=pin)
        send_deadline = time.monotonic() + SEND_WAIT
        if on_core:
            # Let registered sends start while the old caller still has authority. Recheck before the work prompt.
            held_sends(workspace, me, old_created_ms, send_deadline)
        if watch and remaining_jobs(jobs) and watch.poll() is not None:
            fail("the prepared watchdog exited before ownership transferred", EXIT["record_failed"])
        waits, rejected = None, []

        def verify_accepted():
            if not on_core and not attempts.accepted(data, pane):
                raise OSError(f"the process that accepted the handoff no longer runs in {pane}, or it is stopped")

        def verify_commit():
            # The lock can outlast a pane or its local record. Check the receiver before excluding the sender for good.
            if live_candidate(data, pane, name) != new:
                raise OSError("candidate identity changed")
            verify_caller(on_core, me, workspace, old_record, saved, retired=on_core, excluded=True)
            verify_accepted()  # Last: a process that comes later gets nothing from `authorization`.

        try:
            verify_caller(on_core, me, workspace, old_record, saved)
            if on_core:
                retirement_attempted = True
                if not set_role(me, workspace, old_record, "coordinator", RETIRED_ROLE):
                    fail(f"cannot verify retirement of {me}. Inspect both panes and the journal.", EXIT["record_failed"])
                attempts.save(data, "retired")
                # After the retirement, before the unlink: no later registration or claim of the caller can send.
                waits, rejected = wait_record(workspace, dict(old_record, address=me), pane)
            attempts.save(data, "excluding")
            verify_caller(on_core, me, workspace, old_record, saved, retired=on_core)
            verify_accepted()
            excluded = True
            if not on_core:
                attempts.publish(Path(retired_path(me)), key)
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
                    if_open.append(data)
                    carry_goal(on_core, data, own_harness, agent)
                    if on_core:
                        clear_handoff_tag(data, pane, name)
                        label_predecessors(data, pane)
                finish_attempt(data, "failed", str(exc))
                owner = f"Only {pane} owns the work." if state == "committed" else "Ownership is unknown."
                fail(f"Commit error: {exc}. {owner} No work prompt or close sent. "
                     f"Inspect --reconcile --attempt {data['attempt']}.", EXIT["send_failed"])
        if data:
            finish_attempt(data, "failed", getattr(exc, "cause", None) or str(exc) or type(exc).__name__)
        undo()
        if isinstance(exc, OSError):
            fail(str(exc), EXIT["record_failed"])
        raise

    # The marker now assigns the work to the new pane. No outcome of the second send returns it to the caller, except on
    # Herdr 1 a failure that is known to come before the work prompt was typed: a refusal of ask.py, an ask.py that did
    # not start, or a failed local step before the send (status "failed").
    # The goal of the space goes with it, before the tag of the new pane goes: its first turn end as coordinator holds it.
    if_open.append(data)
    goal = carry_goal(on_core, data, own_harness, agent)
    if on_core:
        clear_handoff_tag(data, pane, name)
        label_predecessors(data, pane)
    outcome = None
    withdrawn = False
    status = "failed"
    why = None
    kept = False
    notes = []
    question = False

    def take_back(reason):
        """Herdr 1, nothing was typed: withdraw the marker and fail, then the old coordinator gets its work back (undo).
        Its record comes back first: with a full disk the new pane must keep the work. Until undo removes the .retired
        marker, that record gives no rights. This returns when the record cannot be written or the marker can still be
        there: the transfer stands."""
        nonlocal status, withdrawn
        if on_core or not record_absent(me):
            return
        try:
            write_record(me, saved)
        except OSError:
            return
        if read_record(me) != saved or not attempts.withdraw(data):
            remove_record(me)  # The state after a normal exclusion.
            return
        status, withdrawn = "failed", True
        fail(f"No work prompt was typed in {pane}: {reason}. The transfer is taken back.", EXIT["record_failed"])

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
        held, unread, open_now = (held_sends(workspace, me, old_created_ms, send_deadline, waits, since=started)
                                  if on_core else ({}, [], None))
        unread = list(dict.fromkeys(rejected + unread))  # the rows that the snapshot rejected are named too
        prompt = second_prompt(path, record_file, me, key, question=question, kept=kept, notes=notes, waits=waits,
                               held=held, unread=unread, open_now=open_now, harness=harness, goal=goal)
        # The acceptance row predates the final ledger read. Save its decisions, not the prompt or task text.
        held_rows = [dict(key=key, pane=task["pane"], send=task.get("send"), result=task.get("result"))
                     for key, task in held.items()]
        attempts.save(data, "sending", kept=kept, recovery_required=bool(question or notes or opts["allow_unknown"]),
                      agent=agent, old_harness=own_harness, held_sends=held_rows, unread=unread,
                      open_now=sorted(open_now) if open_now is not None else None,
                      work_digest=hashlib.sha256(prompt.encode()).hexdigest())
        status = "unknown"
        ok, why = send_second(pane, prompt, harness, sid, pin, lambda: attempts.save(data, "sending", resend=True))
        status = "delivered" if ok else "unknown"
        if not ok and why.startswith((NOT_TYPED, NOT_STARTED)):
            take_back(why)
        if ok:
            # Budget the initial checks and close, sender exit, and each bounded watchdog try.
            retry = CLOSE_TRIES * (20 + 30 + REMOVE_SECONDS + 20 + CLOSE_PAUSE) if can_stop else 0
            now, grace = time.time(), (opts["job_limit"] if kept else 0)
            data["cleanup_deadline"] = now + CLOSE_SECONDS + retry + grace
            if on_core:
                data["cleanup_check"] = now + CLEANUP_CHECK + grace  # An early word. The observer keeps its deadline.
        attempts.save(data, "sent")
        if not ok:
            fail(f"work delivery unconfirmed: {why}; only {pane} owns the work. "
                 f"The successor must run --reconcile --attempt {key} before adoption. Never resend.",
                 EXIT["delivery_unconfirmed"])
        outcome = b"D"
        question_note = " The new coordinator waits on a question or an approval." if why else ""
        print(f"work delivered: new pane {pane} {name}, record {record_file}.{question_note}", flush=True)
    except OSError as exc:
        why = why or str(exc)
        if status == "failed":
            take_back(why)
        failure = {"unknown": "delivery_unconfirmed", "delivered": "close_failed", "failed": "send_failed"}
        fail(f"Cannot complete delivery record during handoff to {pane}: {exc}", EXIT[failure[status]])
    except BaseException as exc:
        why = why or str(exc) or type(exc).__name__
        if status == "failed" and not withdrawn:
            take_back(why)
        raise
    finally:
        if not finish_attempt(data, status, why):
            outcome = None
        if outcome is None or not kept:
            abort_watchdog(watch)
        if withdrawn:
            undo()
        elif outcome is None:
            print(f"No close authorized for {me}. Use --reconcile --attempt {data['attempt']}. "
                  f"Inspect {pane} and {record_file}; never repeat an uncertain send. "
                  f"Only {pane} owns the work.", flush=True)

    if outcome is None:
        fail("Delivery succeeded but the outcome write is unconfirmed. Inspect the journal.", EXIT["close_failed"])
    if not on_core:
        clear_handoff_tag(data, pane, name)  # Only now: until the delivery the tag binds the work to the process.
    try:
        verify_caller(on_core, me, workspace, old_record, saved, retired=on_core, excluded=True)
    except CallerGone as exc:
        abort_watchdog(watch)
        if not on_core:
            clear_retirement(me, key)
        record_cleanup(data, exc.state)
        if notes:
            fail(f"Cleanup: {'; '.join(notes)}. Inspect {pane} and {record_file}.", EXIT["close_failed"])
        return
    except OSError as exc:
        abort_watchdog(watch)
        record_cleanup(data, "failed")
        fail(f"{exc}. No close sent. Only {pane} owns the work.", EXIT["close_failed"])
    else:
        if kept:
            if release_watchdog(watch, outcome):
                requested(data)
            else:
                notes.append(f"Automatic close unconfirmed for {me}; inspect its jobs before manual close")
    if notes:
        record_cleanup(data, "failed")
        print(f"Cleanup: {'; '.join(notes)}. Inspect {pane} and {record_file}.", flush=True)
        sys.exit(EXIT["close_failed"])
    if not kept:
        close_previous(dict(found, record=old_record), me, workspace, pane, agent, can_stop=can_stop,
                       retired_label_ok=on_core, outcome=outcome, transfer=data)


if __name__ == "__main__":
    main()

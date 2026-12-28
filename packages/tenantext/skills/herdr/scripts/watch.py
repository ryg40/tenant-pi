#!/usr/bin/env python3
"""Wait until a result file exists and is not empty. Pi, Claude Code and agy show the wait.

Usage: watch.py --pane <pane-id> --file <path> [--timeout SECONDS] [--blocked [--stopped]] [--task KEY --space ID]
       watch.py --collect [--peek] [--session ID] [--delivered KEY:OUTCOME,...] [--json]
       watch.py --ack KEY:OUTCOME,... [--session ID] [--json]
       watch.py --show <key>
       watch.py --register --pane <pane> (--prompt-file <file> [--held] | --wait-only) [--result <file>]
                [--timeout SECONDS] [--label TEXT] [--session ID] [--then TEXT] [--duty NAME]
                [--reviews <full hash | range | task key | pane address>] [--round <1..99>]
       watch.py --task <key> --space <space> [--wait-only] [--attempt NUMBER] [--timeout SECONDS | --handoff]
       watch.py --follow [--seen KEY:MARK,...]
       watch.py --stop <key>

The pane is the target that writes the file. The command writes the watch record of ask.py for it, checks the file
every 2 seconds, and removes the record at its end. It sends nothing. Without --blocked it reads no pane.

--blocked  also read the status of the pane every 10 seconds, each read bounded to 20 seconds. A pane that waits on a question or an approval ends the
           wait with exit 4 and the screen tail. This option selects the backend first (contract.json, `backend`).
           In a space with the auto-approval on (full edition only, when present), an agy permission card is no stop: the wait presses the
           key of option 1 (allow this call), checks that the card is gone, prints one line, logs the press and goes on.
           A card that stays after the second press ends the wait with exit 4 and one line that says so.
           A Claude Code card that names the time after which it refuses itself is no stop either: the wait goes on for
           that time plus 30 seconds, and ends with exit 4 when the pane is still blocked then. It presses no key.
           --stopped: ask.py saw the pane stop after its send, so a first status read that fails ends the wait with exit 4.
           For a file wait, delegate.py passes --task and --space to check its --held claim before each press.

The task ledger (herdr-core only): one private file per space lists each task pane that a coordinator watches.
--collect   run it before each report. It compares each task with its live terminal (creation time, parent, space,
            role and role label, turn) and with the authority of your pane, and prints one page of the ledger:
            requested, done with proof, running with the agent, blocked with the decision, next check, and the finished
            replies that fit on the page (a long reply as its path, its size and a part). It marks each shown reply
            as shown; --ack with the KEY:OUTCOME list of the page makes them collected. A shown reply with no --ack
            comes again at the next collect. A reply that is not on the page stays ready for the next page.
            A task of another coordinator counts only when the handoff journal names your pane as its accepted
            successor, or when that coordinator has ended and your pane holds the coordinator record of the space.
            On a mismatch the task is blocked and nothing of it is read. It sends no input, starts no watcher and
            closes nothing. --peek changes nothing and shows no reply. --delivered names the replies that reached
            this session as a notification; a task with a result file still comes on the page, because the
            notification names the file only. --json reports the follow_protocol for both collect and peek.
            In a JSON peek, each pane gets wait metadata for its open tasks, even for those that do not fit in the text.
            Only a matching handoff may resume a wait.
            A result file that comes after the wait of its task ended (a timeout, a question) is a ready reply too.
--show      the reply of a collected task again (until the retention removes the task, 7 days after its end).
--register  record a task before its send and return its key and reserved attempt number as JSON.
            --held: the calling process sends and waits itself (delegate.py), so the task is claimed for it.
            --then and --duty: the next step after the result, as a duty (duty.py) in the same write as the task.
            --duty joins the open duty of that name or makes it. A refused duty records nothing (exit 5).
            The row keeps the model ID, the thinking level, the account and the source of the model choice from the
            pane record; a value that is not known is null. It is the model at the start of the pane: a later /model is
            not seen, and an alias of the harness stays an alias. When native arguments after -- can set the model or
            the level, both are null and the source is "native arguments".
            --reviews and --round, for a reviewer pane only: what the task reviews and the number of the review round.
            Give the full hash of a commit. A short hash, a branch or a tag becomes its full hash when the repository
            of the pane has it. HEAD, @, a task key, a pane address and another text stay as given.
--attempt   with --task: claim only the attempt reserved by this registration, never a later wait. Without
            --attempt, the wait takes a new attempt number.
--task      the watcher of one task, independent of the agent process: it sends the task one time with ask.py
            (never with --wait-only), waits for the reply or the result file, and publishes the outcome in the ledger.
            The pane that starts it needs the authority of --collect over the task. herdr-core counts a turn when it
            ends (the status leaves working), so the wait of a task ends at the count after its send. A card in the
            task turn keeps the task: the wait after the approval reads the end of the same work, also when it ended
            before the wait, and also after a second card when the wait starts while that card shows. More turns
            after a card can be one more approval or a later turn: the count does not tell which. A task whose send
            has no turn count (never sent, refused or not known) gets no wait.
            After a refused send (NOT SENT:), send the task again as a new task; when the delivery is not known, read
            the pane with last-reply.py before any second send.
--handoff   with --task and --wait-only: follow the attempt in the accepted handoff until its watcher ends.
            Resume an interrupted wait under its original key and deadline. No send and no automatic approval.
--follow    one wait for all open tasks of the space, also for a task that starts later. It ends when at least one task
            has a ready reply, is blocked or is past its deadline, and prints one line for each such task with its
            next step. Its end wakes the session: collect, then start the command of its last line. It sends
            nothing, answers no card, claims no task, prints no reply and changes no row. A ready reply that a collect
            would refuse counts as blocked, with the cause. It follows a task only with the authority of --collect, and
            names the other open tasks (the first 20, then their count). A task whose watcher ended with no outcome
            counts as blocked. A wait that can still resume (--handoff) gets 10 seconds first. A live watcher gets 60
            seconds after the deadline for its own outcome. A second --follow of the same pane ends with exit 3 and
            names the first one. With no open task it ends at once.
--seen      with --follow: the blocked tasks that an earlier --follow named. Each one stays quiet until it has a new
            attempt or outcome, its result file arrives, or it needs another step. A reply that a collect takes is never quiet.
--stop      the task stays stopped. Linux signals the watcher when it can verify it. On macOS the watcher can
            finish or time out. The pane keeps running.

Exit codes: 0 the file is a regular file and not empty (--collect, --ack, --show, --register, --stop: done;
--follow: a task needs the session, or no open task is left)
| 2 usage, a refused ledger call or a ledger error | 4 (--blocked) the pane waits on a question or an approval that
the auto-approval does not answer | 124 timed out (default --timeout 3600, 0 checks once; run it again)
--task exits with the code of ask.py or of the file wait, and with 2 when it refuses or when the terminal does not
match. --follow: 3 a wait of this pane for all tasks runs already. --register: 3 the pane has an open task (a running watcher, a send in progress or a reply that waits for a
collect), or with --wait-only its turn has a final task (collected or stopped; a stop is not revived); 5 the pane
was started by another coordinator, or its open task is not yours, or its terminal does not match the record, or the
identity of your terminal or of the pane cannot be checked (a lookup error), or with --wait-only the newest task of
the pane is a file task that the turn count no longer matches (read its result file, then stop the task), or the duty
of --then or --duty is refused, or --reviews or --round came for a pane that is no reviewer: nothing was recorded or
read.
"""
import atexit
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import (AGY_EFFORT, CONTRACT, DUTY_LIMITS, TASK_FINAL, THINKING, DutyRefused, HandoffRefused, LedgerError, agent_info,  # noqa: E402
                     begin_watch, card_seconds, clip, core_get, core_info, duty_damage, duty_name, duty_steps, duty_task, duty_value, duty_words,
                     duty_writer, core_harness, core_record, core_role, core_screen, core_terminals, detect_backend, herdr_app_pane,
                     handoff_recheck, handoff_wait, is_retired, ledger_dir, ledger_path, ledger_read, ledger_update, locked_file, new_task_key, no_reply_line,
                     private_dir, process_alive, process_start, read_record, refuse_handoff, require_backend, require_handoff_ready, review_problem,
                     say_name, screen_tail, spawn_owner, task_apply_outcome, task_authority, task_dir, task_files,
                     task_end_turn, task_publish, task_send_state, task_session_id, task_session_problem, task_terminal, task_turn_problem,
                     task_wait_end, this_process, turn_problem, wait_snapshot, watch_dir)
from owner_words import missed  # noqa: E402

POLL_SECONDS = 2
STATUS_SECONDS = 10  # --blocked: how often the status of the pane is read
READ_SECONDS = 20  # --blocked: the longest status or screen read; a stalled CLI cannot hold the wait
BLOCKED_EXIT = CONTRACT["ask"]["exit"]["blocked"]["code"]
WATCH_EXIT = {name: entry["code"] for name, entry in CONTRACT["watch"]["exit"].items()}
CARD_GRACE = CONTRACT["watch"]["self_ending_card"]["grace_seconds"]
BLOCKED_LINE = CONTRACT["ask"]["blocked_line_prefix"]
HERE = os.path.dirname(os.path.abspath(__file__))
TASK_ROLES = ("researcher", "scout", "worker", "reviewer")
SEND_SECONDS = 120  # a task with a result file: the send only delivers it; the file wait does the long wait
MAX_CHARS = 1_000_000  # the output file keeps the full reply
# One --collect page stays below the 65,536 characters that the Pi extension keeps of a call: its whole JSON output,
# escapes counted, is at most PAGE_CHARS. A reply that does not fit gives PART_CHARS, or only its path and size.
PAGE_CHARS = 40000
BASE_CHARS = 16000  # the ledger rows of one page; more rows are counted, not shown
REPLY_CHARS = 12000  # one reply on a page shows at most this many characters
PART_CHARS = 2000
FIELD_CHARS = 200  # a pane, a name, a role, a label or a verdict line on a page
STEPS_SHOWN = 3  # the open duties of one reply on a page
PATH_CHARS = 4096  # a proof path on a page (PATH_MAX of Linux)
SHOW_CHARS = 40000  # --show: one collected reply
NEXT_CHECK_SECONDS = 300
GIT_SECONDS = 5  # one lookup of a commit of --reviews
START_GRACE = 60  # a requested task with no watcher yet: its watcher can still be starting
RESUME_GRACE = 10  # --follow: an interrupted wait can still get its --handoff wait, which looks every 2 seconds
LATE_GRACE = 60  # --follow: after the deadline, a live watcher still publishes its own outcome
FOLLOW_SHOWN = 20  # --follow: the task lines of one wake; the next --follow names the others
FOLLOW_PROTOCOL = 1  # Complete attempt metadata in peeks and SIGUSR1 protection before a handoff claim.


def answer(pane, backend, task=None):
    """The answer step of the agy auto-approval helper (full edition only). Without that module (an edition with no agy), every
    blocked pane stays blocked: ("blocked", None), as with the auto-approval off."""
    try:
        import auto_approve
    except ModuleNotFoundError as exc:
        if exc.name != "auto_approve":
            raise
        return "blocked", None
    if task is None:
        return auto_approve.answer(pane, backend)
    # The wait of a task can outlive its coordinator. auto_approve checks the caller itself before each key (a caller
    # that is gone, retired or in a handoff presses no key, and the wait ends with exit 4); this callback adds the claim.

    def may_press(space):
        if backend != "core" or space != task["space"]:
            return False
        # No lock until the key, so a slow key cannot block other ledger writes: the helper runs this read in its
        # final checks and discards a run that takes longer than its FRESH_SECONDS.
        try:
            row = ledger_read(space)["tasks"].get(task["key"])
        except (OSError, RecursionError):
            return False
        return (row is not None and row.get("pane") == pane and row.get("state") == "sent"
                and row.get("attempt") == task["attempt"] and row.get("watcher") == task["watcher"])

    return auto_approve.answer(pane, backend, may_press=may_press)


def usage(msg=None):
    print((f"error: {msg}\n" if msg else "") + __doc__, file=sys.stderr)
    sys.exit(2)


def parse(argv):
    opts = {"pane": None, "file": None, "timeout": "3600", "blocked": False, "stopped": False, "task": None, "space": None}
    i = 0
    while i < len(argv):
        key = argv[i][2:] if argv[i].startswith("--") else None
        if key in ("blocked", "stopped"):
            opts[key] = True
            i += 1
            continue
        if key not in opts or i + 1 >= len(argv):
            usage()
        opts[key] = argv[i + 1]
        i += 2
    if not opts["pane"] or not opts["file"]:
        usage()
    if (opts["task"] is not None or opts["space"] is not None) and not (opts["task"] and opts["space"]):
        usage("--task needs a key and --space")
    try:
        opts["timeout"] = int(opts["timeout"])
    except ValueError:
        usage()
    if opts["timeout"] < 0:
        usage()
    return opts


def ready(path):
    """A regular file that is not empty: a folder or a device is never a result."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size > 0


def status_reader(pane, found=None):
    """(status, screen, backend) for the pane on the selected backend. status() gives the agent info of the pane
    (core_info), or {} when the pane is gone or cannot be read.
    `found` is a result of require_backend: a watcher selects the backend one time, at its start."""
    found = found or require_backend("watch", core=True)
    if found["backend"] == "core":
        def status():
            state, terminal = core_get(pane)
            live = state == "ok" and terminal.get("state") == "live"
            return dict(core_info(terminal), created_ms=terminal.get("created_ms")) if live else {}
        return status, lambda: core_screen(pane, 40), "core"
    return (lambda: agent_info(pane, timeout=READ_SECONDS) or {},
            lambda: screen_tail(pane, 40, timeout=READ_SECONDS), found["backend"])


def stop_in_turn(task, info):
    """The task pane stopped in its task turn (`info` of status_reader): the work after the stop ends the turn one count
    later (task_wait_end). Without this, a later wait on the task would take that work for another turn."""
    def change(data):
        row = data["tasks"].get(task["key"]) or {}
        if (row.get("state") == "sent" and row.get("attempt") == task["attempt"]
                and row.get("watcher") == task["watcher"] and row.get("created_ms") == info.get("created_ms")
                and isinstance(info.get("turn"), int) and task_end_turn(row) == info["turn"]):
            row["wait_turn"] = info["turn"] + 1
    with contextlib.suppress(OSError):  # the wait for the file does not need the count
        ledger_update(task["space"], change)


def wait_file(pane, path, timeout, reader=None, answer_cards=True, out=None, task=None, stopped=False):
    """Wait for the result file. Return the exit code: 0 ready, 4 the pane is blocked, 124 timed out.

    `reader` is the result of status_reader (None: no pane read). `answer_cards`: the auto-approval may answer an agy
    permission card; a recovery watcher passes False and only reports the stop. `task`: the ledger task of the wait.
    `stopped`: as --stopped. A Claude Code card that ends by itself (card_seconds) keeps the wait until CARD_GRACE after
    its time, counted from the first sight: a time that rises on that card gives no more. Each other stop ends the wait.
    """
    out = out or sys.stdout
    status, screen, backend = reader or (None, None, None)
    deadline = time.monotonic() + timeout
    checked = None
    card = None  # (turn count of the pane, end of the wait) of the self-ending card in the pane
    while not ready(path):
        if status and (checked is None or time.monotonic() - checked >= STATUS_SECONDS):
            checked = time.monotonic()
            info = status()
            if stopped and not info.get("agent_status") and not ready(path):
                print(f"{BLOCKED_LINE} ask.py saw the pane {pane} stop, and its status cannot be read now. A question shown "
                      "here is from the time of the send: look at the pane first.", file=out, flush=True)
                return BLOCKED_EXIT
            stopped = False
            if info.get("agent_status") not in ("blocked", None):  # a failed read says nothing about the card
                card = None
            elif info.get("agent_status") and not ready(path):
                outcome, line = answer(pane, backend, task) if answer_cards else ("blocked", None)
                if outcome != "blocked":
                    if line:
                        print(line, file=out, flush=True)
                else:
                    first = card is None or card[0] != info.get("turn")
                    if task and first:
                        stop_in_turn(task, info)
                    text = screen()
                    seconds = card_seconds(text) if info.get("agent") == "claude" else None
                    if seconds is not None and first:
                        card = info.get("turn"), time.monotonic() + seconds + CARD_GRACE
                    if seconds is None or time.monotonic() >= card[1]:
                        now = status()  # the stop can end during the screen read; a failed read is no proof of that
                        if not now or all(now.get(k) == info.get(k) for k in ("agent_status", "turn")):
                            print(*filter(None, [line]), f"{BLOCKED_LINE} the pane {pane} waits on a question or an "
                                  f"approval, and {path} is not ready. Show this to the user; do not answer it yourself.",
                                  "--- screen tail ---", clip(text, 3000), sep="\n", file=out, flush=True)
                            return BLOCKED_EXIT
                        if now.get("agent_status") == "blocked" and time.monotonic() < deadline:
                            checked = None  # another stop: read it at once
                            continue
        left = deadline - time.monotonic()
        if left <= 0:
            print(f"TIMED OUT: {path} is still absent or empty after {timeout} seconds.", file=out, flush=True)
            return 124
        time.sleep(min(POLL_SECONDS, left))
    print(f"ready: {path}", file=out, flush=True)
    return 0


def main():
    if sys.argv[1:2] and sys.argv[1] in ("--collect", "--register", "--task", "--stop", "--ack", "--show",
                                             "--follow"):
        return ledger_main(sys.argv[1:])
    opts = parse(sys.argv[1:])
    # A held ledger task exists only on herdr-core. delegate.py starts this wait after its send step, and a handoff
    # can have closed its terminal by then.
    found = {"backend": "core"} if opts["task"] else None
    reader = status_reader(opts["pane"], found) if opts["blocked"] else None
    record = read_record(opts["pane"])
    name = record.get("name") if isinstance(record, dict) else None
    begin_watch(opts["pane"], say_name(name) or name, opts["timeout"])
    task = None
    if opts["task"]:  # --held claims attempt 1 for delegate.py, the parent of this wait.
        task = {"key": opts["task"], "space": opts["space"], "attempt": 1, "watcher": parent_identity()}
    sys.exit(wait_file(opts["pane"], opts["file"], opts["timeout"], reader, task=task, stopped=opts["stopped"]))


# ---------------------------------------------------------------------------
# The task ledger of the space (herdr-core). See _common.py, "The task ledger of a space".
# ---------------------------------------------------------------------------
def ledger_opts(argv, valued, flags):
    opts = {}
    i = 0
    while i < len(argv):
        key = argv[i][2:].replace("-", "_") if argv[i].startswith("--") else None
        if key in flags:
            opts[key] = True
            i += 1
        elif key in valued and i + 1 < len(argv):
            opts[key] = argv[i + 1]
            i += 2
        else:
            usage(f"unknown argument or missing value: {argv[i]}")
    return opts


def caller(found=None):
    """(me, space): the live terminal record of the caller (with its address) and its space. Exit 2 elsewhere."""
    found = found or require_backend("watch", core=True)
    me = herdr_app_pane(found) if found.get("backend") == "core" else None
    if not me:
        fail("the task ledger needs a pane of the Herdr app (herdr-core with the labels herdr.space and herdr.tab). "
             "Nothing was done.")
    me = dict(me, address=me.get("address") or found["terminal"])
    return me, me["labels"]["herdr.space"]


def caller_again(me, space, read=None):
    """A fresh record of the caller of the first check, read by its address: the same live terminal (created_ms), a pane
    of the Herdr app in the same space. The chain of parents is not checked again: a wait in the background form of Pi
    lives on below process 1 when its shell ends. `read`: a result of core_get for that address. Exit 2 elsewhere."""
    state, live = read or core_get(me["address"])
    labels = (live.get("labels") or {}) if state == "ok" else {}
    if (state != "ok" or live.get("state") != "live" or live.get("created_ms") != me.get("created_ms")
            or labels.get("herdr.space") != space or not labels.get("herdr.tab")):
        fail(f"the calling terminal {me['address']} is gone or changed. Nothing was done.")
    return dict(live, address=live.get("address") or me["address"])


def fail(msg, code=2):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def shown(task):
    name = task.get("name")
    return f"{task.get('pane')} ({name})" if name else str(task.get("pane"))


def cached_get():
    """core_get with a cache: one collect or registration reads each terminal one time."""
    seen = {}

    def get(target):
        if target not in seen:
            seen[target] = core_get(target)
        return seen[target]
    return get


def parent_identity():
    pid = os.getppid()
    return dict(this_process(), pid=pid, start=process_start(pid))


def watcher_identity(parent=False):
    """Use the delegate's identity for --held, otherwise the watcher about to claim the task."""
    proc = parent_identity() if parent else this_process()
    if sys.platform == "darwin" and not (proc["boot"] and proc["start"] and proc["host"]):
        fail("Cannot verify the watcher identity. Nothing was sent. Try again.", WATCH_EXIT["refused"])
    return proc


def fingerprint(task):
    """The fields that a concurrent watcher, collect or acknowledgment changes: a row with another fingerprint
    changed after it was checked."""
    return json.dumps([task.get("state"), task.get("watcher"), task.get("attempt"), task.get("claim_pid"),
                       task.get("claim_attempt"), task.get("send"), outcome_id(task), task.get("delivery"), task.get("owner"),
                       task.get("deadline"), task.get("decision")], sort_keys=True)


def outcome_id(task):
    """The identity of the stored outcome of a task, or None. An outcome of an older script has no id: its content
    gives one."""
    outcome = task.get("outcome")
    if not isinstance(outcome, dict):
        return None
    return outcome.get("id") or hashlib.sha1(json.dumps(outcome, sort_keys=True).encode()).hexdigest()[:16]


def sent_turn_known(task):
    """True when a wait can be matched to the task: it was sent with a turn count (ask.py wrote the receipt), or it is
    a wait-only task. A send that was refused, never made or not known has no reply to wait for."""
    if task.get("send") == "none":
        return True
    return task.get("send") in ("sent", "uncertain") and isinstance(task.get("sent_turn"), int)


def attempt_files(task, attempt):
    """The files of one attempt of the task: each attempt after the first writes its own output file."""
    files = dict(task["files"])
    files["stdout"] = os.path.join(files["dir"], "stdout.txt" if attempt <= 1 else f"stdout-{attempt}.txt")
    return files


def passed_turn(task):
    """The decision for a row whose turn passed. A file task is unresolved: its result file can hold its reply, and no
    chat text stands for it."""
    if task.get("result"):
        return (f"the task is unresolved: read its result file {task['result']}; when the file is empty, read the pane "
                "with last-reply.py; do not send the task again")
    return "read the pane with last-reply.py; do not send the task again"


def read_outcome(task):
    """The outcome file of the last watcher of the task, or None."""
    try:
        with open(task["files"]["outcome"], encoding="utf-8") as f:
            outcome = json.load(f)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(outcome, dict) or outcome.get("watcher") != task.get("watcher"):
        return None
    # Older files have only the full process identity.
    return outcome if outcome.get("attempt", task.get("attempt")) == task.get("attempt") else None


def recover(task, now):
    """A sent task whose watcher ended: take its stored outcome, else mark an interrupted send or a passed deadline.
    Return True when the task changed. A re-arm and a collect call it first, so no stored outcome is lost."""
    if task.get("state") != "sent" or process_alive(task.get("watcher")) is not False:
        return False
    outcome = read_outcome(task) if task.get("watcher") else None
    if outcome:
        task_apply_outcome(task, outcome)
    elif task.get("send") == "sending" and task.get("watcher"):
        task.update(state="blocked", send="uncertain", watcher=None,
                    cause="the send was interrupted, so the delivery is not known",
                    decision="read the pane with last-reply.py; do not send the task again")
    elif (task.get("deadline") or 0) <= now:
        task.update(state="blocked", watcher=None, outcome=None, cause="the watcher ended and the deadline passed",
                    decision="wait again with herdr_watch_start wait_only; never send the task again")
    else:
        return False
    return True


def check_new_result(path):
    """Registration needs proof that the file is missing or empty. A failed poll gives no such proof."""
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        fail(f"cannot check the result file {path}: {exc.strerror}. Nothing was recorded.")
    if not stat.S_ISREG(info.st_mode):
        fail(f"the result path is not a regular file: {path}. Nothing was recorded.")
    if info.st_size:
        fail(f"the result file has content already, so the wait would end at once: {path}. Nothing was recorded.")


def task_model(record):
    """What the pane record knows of the model of a task: a copy, because close.py deletes the record. A value that is
    missing or damaged is None. The model slug of agy can carry the level. Native arguments of the harness can set
    another model than the record names, so the model and the level are then not known."""
    def text(value, limit=200):
        return value if isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() else None

    def account(source):
        value = text(source.get("account"), 40) if isinstance(source, dict) else None
        return None if value is None or "/" in value or "\\" in value else value

    model, thinking, source = text(record.get("model")), record.get("thinking"), text(record.get("model_source"))
    if record.get("harness") == "agy" and model and model.rsplit("-", 1)[-1] in AGY_EFFORT:
        thinking = model.rsplit("-", 1)[-1]
    if record.get("native_model"):
        model, thinking, source = None, None, "native arguments"
    return {"id": model, "thinking": thinking if thinking in THINKING else None, "source": source,
            "account": account(record) or account(record.get("table"))}


def review_target(text, cwd):
    """The text of --reviews with each commit as its full hash. The text as given when it names a pane address or a
    HEAD (the folder of the pane can be another checkout than the one that the caller means), when `cwd` is no absolute
    path (Git would answer from the folder of the caller), or when the repository of `cwd` does not have each commit."""
    if (text is None or not isinstance(cwd, str) or not os.path.isabs(cwd)
            or re.fullmatch(r"(?:[A-Za-z0-9._-]+/)?t[1-9][0-9a-z]*", text)):
        return text
    # No fetch of a missing object, and no repository from the environment of the caller.
    env = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, GIT_NO_LAZY_FETCH="1")
    parts = re.split(r"(\.{2,3})", text)
    # Also ORIG_HEAD, CHERRY_PICK_HEAD and @, alone or with a revision suffix. HEAD+fix and @fix are names of a ref.
    if any(re.match(r"(?:(?:[A-Z]+_)*HEAD|@)(?:\Z|[~^:]|@\{)|@\{", part) for part in parts):
        return text
    for i in range(0, len(parts), 2):
        try:
            p = subprocess.run(["git", "-C", cwd, "rev-parse", "--verify", "--quiet", parts[i] + "^{commit}"], env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=GIT_SECONDS)
        except (OSError, ValueError, subprocess.SubprocessError):
            return text
        parts[i] = p.stdout.strip()
        if p.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", parts[i]):
            return text
    return "".join(parts)


def register(argv):
    o = ledger_opts(argv, ("pane", "prompt_file", "result", "timeout", "label", "session", "then", "duty", "reviews",
                           "round"),
                    ("wait_only", "register", "held"))
    if not o.get("pane") or bool(o.get("prompt_file")) == bool(o.get("wait_only")):
        usage("--register needs --pane and one of --prompt-file and --wait-only")
    if o.get("held") and not o.get("prompt_file"):
        usage("--held needs --prompt-file")
    if problem := review_problem(o.get("reviews"), o.get("round"), "reviewer"):  # the form; the role comes below
        usage(problem)
    has_duty = "then" in o or "duty" in o
    try:
        duty_name(o.get("duty"))
        duty_value("then", o.get("then"))
    except DutyRefused as exc:
        fail(f"{exc}. Nothing was recorded.", WATCH_EXIT["refused"])
    try:
        timeout = int(o.get("timeout", "1500"))
    except ValueError:
        usage("--timeout needs a whole number of seconds")
    # An identity that cannot be checked is a refusal, not a ledger error: the caller then runs no ordinary wait on the
    # pane, which would skip the owner check below.
    found = detect_backend()
    if found.get("backend") != "core":
        fail(f"this pane is not a terminal of herdr-core that can be read now ({found.get('line')}), so the target "
             "cannot be checked. Nothing was recorded or read.", WATCH_EXIT["refused"])
    require_handoff_ready(found, "watch")
    backend = found
    me, space = caller(found)
    if has_duty and (problem := duty_writer(me, space)):
        fail(f"{problem}. Nothing was recorded.", WATCH_EXIT["refused"])
    get = cached_get()
    state, term = get(o["pane"])
    if state != "ok" or term.get("state") != "live":
        fail(f"the identity of '{o['pane']}' cannot be checked: it is no live terminal of this machine "
             f"({state if state != 'ok' else term.get('state')}). Nothing was recorded or read.", WATCH_EXIT["refused"])
    address = term["address"]
    if address == me["address"]:
        fail("the target is your own terminal. Nothing was recorded.")
    if (term.get("labels") or {}).get("herdr.space") != space:
        fail(f"the terminal {address} is in another space. Nothing was recorded.")
    result = os.path.abspath(o["result"]) if o.get("result") else None
    prompt = None
    if o.get("prompt_file"):
        try:
            with open(o["prompt_file"], encoding="utf-8") as f:
                prompt = f.read()
        except OSError as exc:
            fail(f"cannot read the prompt file: {exc}")
    if problem := review_problem(o.get("reviews"), o.get("round"), core_role(term)):
        fail(f"{problem}, and the pane {address} is no reviewer. Nothing was recorded or read.", WATCH_EXIT["refused"])
    record = core_record(term) or {}
    owner = spawn_owner(term, record, get)
    if owner and owner["address"] != me["address"]:
        allowed, why = task_authority({"owner": owner, "space": space}, me, get)
        if not allowed:
            fail(f"the pane {address} was started by {owner['address']}: {why}. Nothing was recorded or read.",
                 WATCH_EXIT["refused"])
    turn, wait_only = term.get("turn"), prompt is None
    live_end = task_wait_end(None, term)[0]  # a new wait-only task: the end of the turn that runs, or of the last one
    try:  # Phase 1, without the lock: the checks of the rows of this pane generation read the live terminals.
        rows = ledger_read(space)["tasks"]
    except LedgerError as exc:
        fail(f"{exc}. Nothing was recorded.")
    target = o.get("reviews")
    if target not in rows:  # the key of a task stays a key, also when a branch has that name
        target = review_target(target, record.get("cwd") or term.get("cwd"))
    review = {key: value for key, value in (
        ("target", target), ("round", int(o["round"]) if "round" in o else None)) if value is not None}
    checked, ended = {}, {}
    path = os.path.realpath(result) if result else None
    for key, row in rows.items():
        if (path and row.get("state") in TASK_FINAL and result_path(row) == path
                and final_pane_ended(key, row, get)):
            ended[key] = row
        if row.get("pane") == address and row.get("created_ms") == term.get("created_ms"):
            allowed, why = task_authority(row, me, get)
            checked[key] = (fingerprint(row), why if not allowed else task_terminal(row, need_live=True, get=get)[0])
    # Check the file after the terminals: a stopped pane can still write until it ends.
    if result:
        check_new_result(result)
    now = time.time()
    task = {"key": new_task_key(), "pane": address, "created_ms": term.get("created_ms"), "parent": term.get("parent"),
            "role": core_role(term), "space": space, "name": term.get("name"), "harness": core_harness(term),
            "task_session": record.get("session"), "label": o.get("label") or None,
            "owner": {"address": me["address"], "created_ms": me.get("created_ms"), "session": o.get("session")},
            "result": result, "timeout": timeout, "registered_at": now, "deadline": now + timeout,
            "send": "requested" if prompt is not None else "none", "sent_turn": None, "reg_turn": turn,
            "wait_turn": live_end if wait_only else None,
            "watcher": None, "attempt": 1, "claim_attempt": 1, "claim_pid": None,
            "state": "requested" if prompt is not None else "sent",
            "outcome": None, "cause": None, "decision": None, "collected": None, "stopped": None,
            "model": task_model(record),
            "review": {"target": None, "round": None, **review} if review else None}
    if o.get("held"):  # delegate.py sends and waits itself: the row is claimed for it in the same write
        proc = watcher_identity(parent=True)
        task.update(send="sending", state="sent", watcher=proc, claim_pid=proc["pid"])
    duty = None

    def note(data, key):
        """The duty of the task, in the same write: a refused one raises, and then the task is not written either."""
        nonlocal duty
        if has_duty:
            path = os.path.abspath(o["prompt_file"]) if o.get("held") else files.get("prompt")
            head = next((line.lstrip("# \t").strip() for line in (prompt or "").splitlines() if line.strip("# \t")), "")
            text = (f"{bounded(head)} (task file {path})" if prompt is not None else
                    o.get("label") or f"the reply of the pane {address}")
            text = text.encode("utf-8", "backslashreplace").decode()[:DUTY_LIMITS["text"]]
            row = duty_task(data, key, o.get("duty"), o.get("then"), text,
                            {"address": me["address"], "created_ms": me.get("created_ms")}, now)
            duty = {"id": row["id"], "then": row.get("then")}

    def change(data):
        # The handoff can retire the caller during the checks above. Check again under the lock: the handoff driver
        # takes its snapshot of the open waits under the same lock after the retirement, so the snapshot has each row
        # that passes here.
        refusal = handoff_recheck(backend, space if has_duty else None)
        if refusal:
            raise HandoffRefused(refusal)
        # The rows of this pane generation, newest first: the choice never depends on the order of the keys.
        rows = sorted(((key, other) for key, other in data["tasks"].items()
                       if other.get("pane") == address and other.get("created_ms") == task["created_ms"]),
                      key=lambda item: item[1].get("registered_at") or 0, reverse=True)
        before = {key: fingerprint(other) for key, other in rows}
        for key, other in rows:  # one watcher per pane: a running watcher or a send in progress comes first
            if other.get("state") not in TASK_FINAL:
                recover(other, now)  # a stored outcome of an ended watcher comes first
                if process_alive(other.get("watcher")) is not False or other.get("send") == "sending":
                    return "watched", dict(other), None
        for key, other in rows:
            if other.get("state") == "requested":
                if now - (other.get("registered_at") or 0) < START_GRACE:
                    return "watched", dict(other), None  # one key for a pane generation before its claim
                other.update(state="stopped", stopped={"by": me["address"], "at": now,
                                                       "why": "never sent; a later registration replaced it"})
            elif not wait_only and other.get("state") == "blocked" and other.get("send") == "not_sent":
                other.update(state="stopped", stopped={"by": me["address"], "at": now,  # a refused send is retired
                                                       "why": "never sent; a later send replaced it"})
        newer = False  # a newer row with a sent turn
        for key, other in rows if wait_only else ():
            # The newest row whose task turn the live terminal still shows: one row per turn.
            known = sent_turn_known(other)
            end, problem = task_wait_end(other, term) if known else (None, "not sent")
            if problem:  # another turn: this row is never waited on again
                cause = f"{problem}, so no wait reads this task"
                open_row = known and other.get("state") not in TASK_FINAL + ("ready",)
                if open_row and other.get("cause") != cause:
                    other.update(state="blocked", watcher=None, cause=cause, decision=passed_turn(other))
                if open_row and other.get("result") and not newer:
                    # Fail closed: the newest sent task of the pane is a file task that no count matches. A new task
                    # here could read the chat of its own work in place of its file.
                    if key not in checked or checked[key][0] != before[key]:
                        return "changed", dict(other), None
                    if checked[key][1]:
                        return "refused", dict(other), checked[key][1]
                    return "unresolved", dict(other), None
                newer = newer or known
                continue
            if other.get("state") in TASK_FINAL:
                return "final", dict(other), None  # a stop is not revived
            if other.get("state") == "ready":
                return "watched", dict(other), None  # its reply waits for a collect
            if key not in checked or checked[key][0] != before[key]:
                return "changed", dict(other), None
            if checked[key][1]:
                return "refused", dict(other), checked[key][1]
            # Reserve the number before launch. Even a watcher that never claims this wait has its own interruption.
            attempt = (other.get("attempt") or 0) + 1
            other.update(timeout=timeout, deadline=now + timeout, armed_at=now, wait_turn=end,
                         attempt=attempt, files=attempt_files(other, attempt), watcher=None, claim_attempt=attempt, claim_pid=None,
                         state="sent", outcome=None, cause=None, decision=None)
            if review:
                known = other.get("review")
                other["review"] = {"target": None, "round": None, **(known if isinstance(known, dict) else {}), **review}
            note(data, key)
            return "rearm", dict(other), None
        if result:
            task["ended_at_registration"] = [key for key, row in ended.items() if data["tasks"].get(key) == row]
        data["tasks"][task["key"]] = task
        note(data, task["key"])
        return "new", task, None

    try:
        files = task_files(space, task["key"])
        task["files"] = files
        if prompt is not None:
            with open(os.open(files["prompt"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w",
                      encoding="utf-8") as f:
                f.write(prompt)
        how, found, why = ledger_update(space, change)
    except HandoffRefused as exc:
        shutil.rmtree(files["dir"], ignore_errors=True)  # the ledger was not written
        refuse_handoff(exc.args[0], "watch")
    except DutyRefused as exc:
        shutil.rmtree(files["dir"], ignore_errors=True)
        fail(f"{exc}. Nothing was recorded.", WATCH_EXIT["refused"])
    except (LedgerError, OSError) as exc:
        fail(f"{exc}. Nothing was recorded.")
    if how != "new":
        shutil.rmtree(files["dir"], ignore_errors=True)
    if how in ("watched", "final"):
        print(json.dumps({"key": found["key"], how: True, "state": found.get("state"), "space": space}))
        print(f"the pane {shown(found)} has the task {found['key']} ({found.get('state')}): " + (
            "its turn is final (collected or stopped), and a stop is not revived. Nothing was recorded; "
            f"a collected reply shows with --show {found['key']}." if how == "final" else
            "a running watcher, a send in progress or a reply that waits for a collect. Nothing was recorded; "
            "collect it with --collect."), file=sys.stderr)
        sys.exit(WATCH_EXIT["watched"])
    if how == "changed":
        fail(f"the task {found['key']} of {shown(found)} changed during the registration. Nothing was recorded; "
             "run it again.")
    if how == "refused":
        fail(f"the open task {found['key']} of {shown(found)} is not yours to wait on: {why}. Nothing was read.",
             WATCH_EXIT["refused"])
    if how == "unresolved":
        fail(f"the newest task {found['key']} of {shown(found)} is a file task that the turn count of the pane no longer "
             f"matches ({found.get('cause')}). The task is unresolved: read its result file {found.get('result')}; "
             "when the file is empty, read the pane with last-reply.py. Stop the task with herdr_watch_stop or "
             f"watch.py --stop {found['key']} before a new wait on this pane. Nothing was recorded or read.",
             WATCH_EXIT["refused"])
    reply = {"key": found["key"], "space": space, "result": found.get("result"), "files": found["files"],
             "attempt": found["attempt"], "ledger": ledger_path(space), "pane": address, "name": found.get("name")}
    if how == "rearm":
        reply["rearm"] = True
    if duty:
        reply["duty"] = duty
    if sys.platform == "darwin" and o.get("held"):
        reply["watcher"] = task["watcher"]  # Publish with the identity we checked, not a second fallible read.
    print(json.dumps(reply))


def send_state(out_path):
    """After ask.py: "not_sent" or "blocked" (sent, then stopped) from its marker line, else None."""
    try:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            return task_send_state(f.read())
    except OSError:
        return None


def read_problem(key, space, result):
    """Before the watcher takes a reply: the live terminal, the turn and the session against the row of the task
    (with the send receipt in it). An uncertain match is a problem too."""
    try:
        task = ledger_read(space)["tasks"].get(key)
    except LedgerError as exc:
        return f"the ledger could not be read before the reply was taken ({exc})"
    if not task:
        return "the task left the ledger"
    problem, term = task_terminal(task)
    if problem or result:
        return problem
    return (turn_problem(task, term) or task_session_problem(task, term, "sent_session")
            or task_session_problem(task, term, "wait_session"))


_task_watch = None


def show_task_watch(task, term=None):
    """The wait thread starts the display at most once, even when a follower takes over the wait."""
    global _task_watch
    try:
        if _task_watch is None:
            _task_watch = threading.Thread(target=_write_task_watch, args=(task, term), daemon=True)
            _task_watch.start()
    except Exception:
        pass


def _write_task_watch(task, term):
    """Only the display competes for this lock. It never decides who claims the wait."""
    try:
        folder = task_dir(task["space"], task["key"])
        pane = os.path.basename(watch_dir())
        lock = contextlib.ExitStack()
        while True:
            try:
                lock.enter_context(locked_file(folder, f"watch-{pane}.lock", "watch record", 0))
                break
            except LedgerError:
                time.sleep(POLL_SECONDS)
                if time.time() >= task["deadline"]:
                    return
        record = None
        try:
            atexit.register(lock.close)  # begin_watch registers removal last, so it runs before the unlock.
            name = task.get("name")
            labels = (term or {}).get("labels") or {}
            record = begin_watch(task["pane"], say_name(name, labels.get("where")) or name,
                                 max(1, int(task["deadline"] - time.time())))
        finally:
            if not record:
                lock.close()
    except Exception:
        pass


def follow_handoff(key, space, me):
    """The old watcher can still run when the work prompt arrives. Follow only its claim, never a second send."""
    while True:
        row = ledger_read(space)["tasks"].get(key)
        if not row or row.get("key") != key or row.get("space") != space:
            fail(f"task {key}: no matching task in this space.")
        if not task_authority(row, me, handoff=True)[0]:
            fail(f"task {key}: no matching open wait in this handoff. Collect the ledger.")
        if row.get("state") in ("ready", "collected"):
            print(f"task {key}: the previous watcher finished. Collect the ledger.")
            sys.exit(0)
        if not handoff_wait(row):
            fail(f"task {key}: the wait ended or its deadline passed. Collect the ledger.")
        alive = process_alive(row.get("watcher"))
        if alive is None:
            fail(f"task {key}: cannot verify the old watcher. Collect the ledger.")
        if not alive:
            return row
        show_task_watch(row)
        time.sleep(POLL_SECONDS)


def watch_task(argv):
    """The watcher of one task. It needs no agent process: it ends with the outcome in the ledger."""
    o = ledger_opts(argv, ("task", "space", "timeout", "attempt"), ("wait_only", "handoff"))
    handoff = o.get("handoff")
    if handoff and (not o.get("wait_only") or "timeout" in o):
        usage("--handoff needs --wait-only and keeps the original deadline")
    key, space, wait_only = o.get("task"), o.get("space"), bool(o.get("wait_only"))
    if not key or not space:
        usage("--task needs a key and --space")
    override = None
    if o.get("timeout"):
        try:
            override = int(o["timeout"])
        except ValueError:
            usage("--timeout needs a whole number of seconds")
        if override < 1:
            usage("--timeout needs 1 or more seconds")
    found = require_backend("watch", core=True)  # one time: a watcher that outlives its agent descends from no pane
    if found.get("backend") != "core":
        fail("the task ledger needs herdr-core")
    me, mine = caller(found)
    if mine != space:
        fail(f"task {key} is a task of the space {space}, and this pane is in {mine}. This watcher ends.")
    # The background form of Pi keeps its shell until this first line: from here on the wait needs no parent.
    print(f"started: the wait of task {key} passed its caller check.", flush=True)
    proc = watcher_identity()

    def claim(data):
        task = data["tasks"].get(key)
        if not task:
            return "missing", None
        # A legacy watcher increments attempt without updating the reservation fields. Never reuse its old slot.
        reserved = (not handoff and "claim_pid" in task and task["claim_pid"] is None
                    and task.get("claim_attempt", task.get("attempt")) == task.get("attempt")
                    and not task.get("watcher") and not task.get("outcome"))
        if fingerprint(task) != before or ("attempt" in o and (not reserved or str(task.get("attempt")) != o["attempt"])):
            return "changed", task
        if task.get("state") in TASK_FINAL or task.get("state") == "ready":
            return "final", task
        if process_alive(task.get("watcher")) is not False:
            return "watched", task
        now = time.time()
        recover(task, now)  # a stored outcome of an ended watcher is never lost by a new attempt
        if task.get("state") == "ready":
            return "final", task
        if handoff and (task.get("space") != space or handoff_wait(task) != original):
            return "changed", task
        if wait_only:
            if not sent_turn_known(task):
                return "unsent", task  # never sent, refused or not known: a wait sends nothing and reads nothing
            if term and not problem:  # the rule of the registration, also for a result file
                end, why = task_wait_end(task, term)  # the live terminal is still in the task turn
                if why:
                    task.update(state="blocked", watcher=None, cause=f"{why}, so no wait reads this task",
                                decision=passed_turn(task))
                    return "turn", task
                task["wait_turn"] = end
                if task.get("send") == "none" and not task.get("wait_session"):
                    task["wait_session"] = task_session_id(term)
        elif task.get("send") != "requested":
            return "sent", task  # the task is never sent a second time
        elif not problem:
            task["send"] = "sending"
        # Only the numbered child of a registration claims its reserved number. Any other wait takes a new number, so
        # a direct wait after a failed numbered child never repeats the interruption of that child.
        attempt = task["attempt"] if "attempt" in o else (task.get("attempt") or 0) + 1
        if override:
            task.update(timeout=override, deadline=now + override)
        if handoff:
            task.update(owner={"address": me["address"], "created_ms": me["created_ms"], "session": None})
        # The previous timeout or interruption is not the outcome of this attempt.
        task.update(watcher=proc, claim_attempt=attempt, claim_pid=proc["pid"], state="sent", outcome=None,
                    cause=None, decision=None, attempt=attempt, files=attempt_files(task, attempt))
        return "ok", dict(task)
    try:
        row = follow_handoff(key, space, me) if handoff else ledger_read(space)["tasks"].get(key)
        if not row:
            fail(f"task {key}: no such task. This watcher ends.")
        original = wait_snapshot(row) if handoff else None
        for retry in range(2):
            if handoff:
                me = caller_again(me, space)  # the coordinator can change while the previous watcher still runs
            get = cached_get()
            allowed, why = task_authority(row, me, get, handoff=handoff)
            if not allowed:
                fail(f"task {key} is not yours: {why}. Nothing was sent or read. This watcher ends.")
            problem, term = task_terminal(row, need_live=True, get=get)
            if handoff:
                problem = (problem or task_session_problem(row, term, "sent_session")
                           or task_session_problem(row, term, "wait_session"))
                if problem:
                    fail(f"task {key}: {problem}. This watcher ends.")
            before = fingerprint(row)
            if handoff:
                # Pi sends SIGUSR1 to stop an observer. Its ledger read can race this claim.
                # From here we either publish or exit on refusal. An explicit --stop still uses SIGTERM.
                signal.signal(signal.SIGUSR1, signal.SIG_IGN)
            how, task = ledger_update(space, claim)
            if not handoff or how != "changed" or retry:
                break
            # A collect may have applied a saved interruption first. Retry only that same open wait.
            row = ledger_read(space)["tasks"].get(key)
            if not row or row.get("space") != space or handoff_wait(row) != original:
                break
    except LedgerError as exc:
        fail(f"{exc}. The watcher did not start.")
    if how != "ok":
        why = {"missing": "no such task", "final": "the task is ready, collected or stopped",
               "changed": "the task changed while this watcher started", "watched": "another watcher runs for it",
               "unsent": "it has no send with a turn count (never sent, refused or not known), and a wait sends nothing",
               "sent": "it was sent before; it is never sent again", "turn": (task or {}).get("cause")}[how]
        fail(f"task {key}: {why}. This watcher ends.")
    files = task["files"]
    timeout = max(1, int(task["deadline"] - time.time()))
    if not problem:
        show_task_watch(task, term)
    outcome = {"watcher": proc, "attempt": task["attempt"], "exit": None, "stdout": files["stdout"]}
    with open(files["stdout"], "w", encoding="utf-8") as out, open(files["stderr"], "a", encoding="utf-8") as err:
        def ask(*args):
            env = dict(os.environ, HERDR_WATCH_PARENT=str(os.getpid()))
            p = subprocess.run([sys.executable, os.path.join(HERE, "ask.py"), task["pane"], *args,
                                "--max-chars", str(MAX_CHARS)], stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=env)
            out.flush()
            return p.returncode if p.returncode >= 0 else 128 - p.returncode
        if problem:
            outcome["cause"] = (problem, "nothing of this pane was sent or read; check it with panes.py and decide")
            print(f"STOPPED: {problem}. Nothing was sent or read.", file=out, flush=True)
            code = 2
        elif not wait_only:
            code = ask("--file", files["prompt"], "--timeout", str(min(SEND_SECONDS, timeout) if task["result"] else
                                                                  timeout), "--task", key, "--space", space)
            outcome["send"] = send_state(files["stdout"])
            if task["result"] and (code in (0, 124) or (code == BLOCKED_EXIT and outcome["send"] == "blocked")):
                print("--- result file ---", file=out, flush=True)
                code = wait_file(task["pane"], task["result"], max(0, int(task["deadline"] - time.time())),
                                 status_reader(task["pane"], found), task=task, out=out, stopped=code == BLOCKED_EXIT)
        elif task["result"]:
            code = wait_file(task["pane"], task["result"], timeout, status_reader(task["pane"], found),
                             answer_cards=False, task=task, out=out)
        else:
            code = ask("--wait-only", "--timeout", str(timeout))
        problem = read_problem(key, space, task["result"]) if code == 0 and not problem else None
        if problem:
            outcome["cause"] = (f"{problem} before the reply was taken", "read the pane with last-reply.py and check "
                                "that the reply is the reply of the task")
            print(f"STOPPED: {problem}. The reply was not taken.", file=out, flush=True)
            code = 2
        if code == 0 and task["result"]:
            print(f"result: {task['result']}", file=out, flush=True)
    state, term = core_get(task["pane"])
    outcome.update(exit=code, at=time.time(), turn=term.get("turn") if state == "ok" else None,
                   status=(term.get("status") or {}).get("state") if state == "ok" else None)
    task_publish(space, key, outcome, files)
    sys.exit(code)


def proof_path(task):
    return task.get("result") or (task.get("outcome") or {}).get("stdout") or (task.get("files") or {}).get("stdout")


def read_proof(task, limit):
    """The proof of a reply: {path, size, text (at most `limit` characters), verdict}. Raise OSError when it cannot be
    read: such a reply is never shown as collected."""
    path = proof_path(task)
    if not path:
        raise OSError("the task names no proof file")
    with open(path, encoding="utf-8", errors="replace") as f:
        size = os.fstat(f.fileno()).st_size
        text = f.read(limit + 1)
    return {"path": path, "size": size, "text": text, "verdict": verdict(path) if task.get("result") else None}


def bounded(value, limit=FIELD_CHARS):
    """A text field of a page: at most `limit` characters."""
    return value[:limit - 3] + "..." if isinstance(value, str) and len(value) > limit else value


def verdict(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                text = line.lstrip("#>*_- \t").strip()
                if text.lower().startswith("verdict"):
                    return bounded(text)
    except OSError:
        pass
    return None


def no_reply(task, proof):
    """The marker of an ask.py output that holds the screen and no reply, else None. A result file is always a reply."""
    return None if task.get("result") else no_reply_line(proof["text"])


def reply_body(proof, mode, notified):
    """The text of one reply on a page. `mode`: "full" (up to REPLY_CHARS), "part" (PART_CHARS) or "path" (no text
    and no verdict). `notified`: the notification of the session carried this reply already."""
    if notified:
        return "(the reply reached this session as a task notification)"
    limit = {"full": REPLY_CHARS, "part": PART_CHARS, "path": 0}[mode]
    text = proof["text"][:limit]
    lines = [f"verdict: {proof['verdict'] or '(no verdict line)'}"] if proof["verdict"] is not None and limit else []
    if text:
        lines.append(text.rstrip())
    if len(proof["text"]) > len(text):
        lines.append(f"[{'cut at ' + str(limit) + ' characters' if limit else 'not on this page'}: the file "
                     f"{bounded(proof['path'], PATH_CHARS)} has the whole reply, {proof['size']} bytes]")
    return "\n".join(lines)


def next_steps(steps, mode):
    """The lines with the next step of a reply: its open duties. On a page with the path alone, each one is short."""
    lines = [f"then: {bounded(' '.join(then.split()), FIELD_CHARS if mode == 'path' else DUTY_LIMITS['then'])} "
             f"(open duty {name})" for name, then in steps[:STEPS_SHOWN]]
    more = len(steps) - STEPS_SHOWN
    return lines + ([f"then: {more} more open duties; see duty.py list"] if more > 0 else [])


def final_pane_ended(key, task, get):
    """A retained final row can still write unless its terminal is known to have ended."""
    pane, created = task.get("pane"), task.get("created_ms")
    if (task.get("key") != key or not isinstance(pane, str) or not pane or "\0" in pane
            or type(created) not in (int, float) or not created > 0
            or not task.get("space") or task.get("role") not in TASK_ROLES):
        return False
    state, term = get(pane)
    return state == "not_found" or (state == "ok" and term.get("state") == "finished"
                                    and not task_terminal(task, get=get)[0])


def result_path(task):
    path = task.get("result")
    return os.path.realpath(path) if isinstance(path, str) and path and "\0" not in path else None


def ended_before(task, candidate):
    """The earlier task and its pane must both have ended before registration. Older rows lack the pane check."""
    ended = candidate.get("ended_at_registration")
    start = candidate.get("registered_at")
    final = task.get(task["state"])
    at = final.get("at") if isinstance(final, dict) else None
    return (isinstance(ended, list) and task["key"] in ended
            and type(at) in (int, float) and type(start) in (int, float) and 0 < at < start)


def shared_results(tasks, ended, get=None):
    """Count all possible writers across owners. Under lock, reuse only unchanged final rows checked before it."""
    paths, shared = {}, set()
    for key, task in tasks.items():
        path = result_path(task)
        if path:
            paths.setdefault(path, []).append(key)
    for keys in paths.values():
        if len(keys) < 2 or all(tasks[k].get("state") in TASK_FINAL for k in keys):
            continue
        if get is not None:
            for key in keys:
                task = tasks[key]
                if task.get("state") in TASK_FINAL and final_pane_ended(key, task, get):
                    ended[key] = task
        writers = [k for k in keys if tasks[k] != ended.get(k)]
        if len(writers) == 1:
            # A writer collected after this task started still owns its proof after its pane closes.
            candidate = writers[0]
            if all(ended_before(ended[k], tasks[candidate]) for k in keys if k != candidate):
                continue
        shared.update(writers)
    return shared


def block_gone(task, shared):
    """A gone pane cannot resolve an ambiguous result or confirm an interrupted send."""
    causes, decisions = [], []
    if task["key"] in shared:
        causes.append(f"another task shares the result file {task['result']}")
        decisions.append(f"check which task wrote the file; then stop this row with watch.py --stop {task['key']}")
    if task.get("send") == "uncertain":
        causes.append("the send was interrupted and delivery is unknown")
        if task.get("result") and ready(task["result"]):
            causes.append(f"the result file {task['result']} is not empty")
            decisions.append("read the file first")
        decisions.append(f"send the task again in a new pane or stop this row with watch.py --stop {task['key']}")
    if not causes:
        return False
    task.update(state="blocked", watcher=None, cause="; ".join(causes), decision="; ".join(decisions))
    return True


def gone_update(task, now, me, shared):
    """Preview a change for an absent terminal. A writer that can still publish takes precedence over cleanup."""
    if task.get("state") == "ready" or process_alive(task.get("watcher")) is not False:
        return
    if block_gone(task, shared):
        return
    path = task.get("result")
    if path and task.get("send") not in ("requested", "not_sent"):
        try:
            info = os.stat(path)
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(info.st_mode):
                raise OSError("the result is not a regular file")
            if info.st_size:
                if task.get("send") not in ("sent", "none") or not sent_turn_known(task):
                    raise OSError("the send is not confirmed")
                # The file can arrive after delegate.py reported its interruption. Publish it under the same key.
                task_apply_outcome(task, late_outcome(task, now))
                return
    if (task.get("outcome") or {}).get("exit") == 0:
        return  # a previously blocked proof must not be lost if the shared file disappeared
    task.update(state="stopped", watcher=None, stopped={"by": me["address"], "at": now, "why": "the terminal is gone"})


def late_outcome(task, now):
    """The outcome of a result file that no watcher took. Its id comes from the outcome that it replaces, so each reader
    names the same outcome, and a later change of the file makes no new one."""
    told = json.dumps([task.get("key"), task.get("attempt"), outcome_id(task)])
    return {"id": hashlib.sha1(told.encode()).hexdigest()[:16], "at": now, "exit": 0, "result": task["result"]}


def late_result(view, now, get, shared):
    """Make a blocked file task ready in `view` when its result file came after its wait ended. Return True then.
    `shared` gives the keys of shared_results. A shared file, an uncertain send and another terminal stay refused, and in
    an open pane also a task that a wait found unresolved (passed_turn). A finished terminal of the task counts as gone,
    as in a collect. An interrupted wait keeps its deadline first: a handoff can still resume it."""
    if (view.get("state") != "blocked" or not view.get("result") or view.get("send") not in ("sent", "none")
            or not sent_turn_known(view) or handoff_wait(view) or not ready(result_path(view) or "")):
        return False
    if get(view.get("pane"))[0] != "not_found":
        problem, term = task_terminal(view, get=get)
        if problem or (term.get("state") != "finished" and view.get("decision") == passed_turn(view)):
            return False
    if view.get("key") in shared():
        return False
    task_apply_outcome(view, late_outcome(view, now))
    return True


def identity_complete(view, key, space):
    """Without a live terminal only the record names the task, so the record must be whole."""
    return bool(view.get("space") == space and view.get("key") == key and view.get("created_ms")
                and view.get("role") in TASK_ROLES)


def reply_check(view, key, space, get, limit=REPLY_CHARS):
    """(refusal, proof) of a ready reply: `refusal` is None or (cause, decision, category). It changes nothing. A collect
    and --follow both use it, so --follow calls no reply ready that a collect then refuses. The category is a fixed word:
    the text of a cause can change with no new need."""
    problem, term = task_terminal(view, get=get)
    absent = get(view.get("pane"))[0] == "not_found"
    ended = absent or (not problem and term.get("state") == "finished")
    if ended:
        if not identity_complete(view, key, space):
            return ("the task identity is incomplete", "check the task record", "identity"), None
        problem = None  # the ledger proof survives the pane; never read an absent terminal
    category = "terminal" if problem else "turn"
    if not problem and not view.get("result"):
        outcome = view.get("outcome") or {}
        if not absent or outcome.get("turn") is not None:
            problem = task_turn_problem(view, term or outcome, outcome)
    if problem:
        return (problem, "nothing of this pane was read; check it with panes.py and decide", category), None
    try:
        if ended and view.get("result") and not ready(view["result"]):
            raise OSError("the result file is missing, empty or not a regular file")
        return None, read_proof(view, limit)
    except OSError as exc:
        return (f"the proof file cannot be read ({exc})", "check the file; the reply stays ready and is not collected",
                "proof"), None


def follow_file(space, me):
    """The lock file of the --follow of one pane. It holds the identity of the process that has the lock."""
    return os.path.join(private_dir(ledger_dir(space)), f"follow-{re.sub(r'[^A-Za-z0-9_-]', '_', me['address'])}.lock")


def follow_holder(space, me):
    """The process identity in the lock file of --follow, or None."""
    try:
        with open(follow_file(space, me), encoding="utf-8") as f:
            holder = json.load(f)
    except (OSError, ValueError):
        return None
    return holder if isinstance(holder, dict) else None


def follow_lock(space, me):
    """The descriptor that holds the lock of --follow, or None when another process has it."""
    import fcntl
    try:
        fd = os.open(follow_file(space, me), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return None
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps(this_process()).encode())
    except OSError as exc:
        fail(f"cannot take the lock of --follow: {exc}. This wait ends.")
    return fd


def follow_need(task, now, key, space, get, shared):
    """(view, kind, text) when an open task needs the session, else (view, None, None). `view` is a copy with the stored
    outcome of an ended watcher or a late result, as a collect shows it: the ledger stays as it is. `kind` names the need: "ready" only
    for a reply that a collect takes now, "refused:<category>" for one that it does not take."""
    view = json.loads(json.dumps(task))
    recover(view, now)
    late_result(view, now, get, shared)
    state, kind, text = view.get("state"), None, None
    if state == "ready":
        refusal, _ = reply_check(view, key, space, get, limit=0)
        kind, text = (f"refused:{refusal[2]}", f"a reply is ready, but it cannot be collected: {refusal[0]}. Decision: {refusal[1]}"
                      ) if refusal else ("ready", "a reply is ready")
    elif state == "blocked":
        # Without an outcome its watcher ended: the same need before and after the deadline.
        kind, text = "blocked" if view.get("outcome") else "ended", f"blocked: {view.get('cause')}. Decision: {view.get('decision')}"
    elif (alive := process_alive(view.get("watcher"))) is not False:
        if (view.get("deadline") or 0) + LATE_GRACE <= now:
            kind, text = "late", "the deadline passed, and " + ("its watcher still runs" if alive else "its watcher cannot be checked")
    elif not view.get("watcher") and now - max(view.get("registered_at") or 0, view.get("armed_at") or 0) < START_GRACE:
        pass  # its watcher is starting
    elif state == "requested":
        kind, text = "unsent", "recorded, but never sent"
    else:
        kind, text = "ended", "the watcher ended with no outcome"
    if text and state in ("sent", "blocked") and (view.get("outcome") or {}).get("exit") in (None, 129, 143):
        text += ". The outcome is not known"
    return view, kind, text


def follow_mark(view, kind):
    """The identity of what --follow told about a task: the wait, its outcome and the kind of the need. A collect does
    not change it."""
    told = [view.get("attempt"), view.get("claim_pid"), outcome_id(view), kind]
    return hashlib.sha1(json.dumps(told).encode()).hexdigest()[:8]


def follow(argv):
    """--follow: wait until an open task of the space needs the session. It only reads: see the usage text."""
    seen = {}
    for item in filter(None, (ledger_opts(argv, ("seen",), ("follow",)).get("seen") or "").split(",")):
        key, _, mark = item.partition(":")
        if not key or not mark:
            usage(f"--seen needs KEY:MARK items, not {item!r}")
        seen[key] = mark
    me, space = caller()
    if is_retired(me):
        fail("this pane is a retired coordinator, and its tasks belong to its successor. This wait ends.")
    lock = follow_lock(space, me)
    if lock is None:
        pid = (follow_holder(space, me) or {}).get("pid")
        print(f"A wait for all open tasks of this pane runs already: process {pid or 'not known'}. This one ends.")
        sys.exit(WATCH_EXIT["watched"])
    try:
        follow_tasks(me, space, seen)
    finally:
        os.close(lock)


def follow_tasks(me, space, seen):
    get, allowed, named, unnamed, waiting = cached_get(), {}, set(), set(), {}
    checked, unread = time.monotonic(), None  # the last good read of the terminals, and the start of failed ones
    fresh = True
    while True:
        if not fresh and time.monotonic() - checked >= STATUS_SECONDS:
            read = core_get(me["address"])
            if read[0] == "error" and time.monotonic() - (unread := unread or time.monotonic()) < LATE_GRACE:
                time.sleep(POLL_SECONDS)  # one failed read is no end of the terminal
                continue
            me, get, allowed = caller_again(me, space, read), cached_get(), {}
            checked, unread, fresh = time.monotonic(), None, True
        if is_retired(me):  # a handoff runs: its end closes this pane, and its rollback gives the authority back
            time.sleep(POLL_SECONDS)
            fresh = False
            continue
        now = time.time()
        try:
            data = ledger_read(space)
        except LedgerError as exc:
            fail(f"{exc}. This wait ends; collect the ledger.")
        mine, need, others, before = {}, [], 0, len(unnamed)
        for key, task in sorted(data["tasks"].items(), key=lambda item: item[1].get("registered_at") or 0):
            if task.get("state") in TASK_FINAL:
                continue
            owner = json.dumps([key, task.get("owner")], sort_keys=True)
            if owner not in allowed:
                allowed[owner] = task_authority(task, me, get)
            ok, why = allowed[owner]
            if not ok:
                others += 1
                if key not in named and len(named) < FOLLOW_SHOWN:
                    print(f"not followed: {key} {shown(task)}: {why}.", flush=True)
                    named.add(key)
                elif key not in named:
                    unnamed.add(key)
                continue
            view, kind, text = follow_need(task, now, key, space, get, lambda: shared_results(data["tasks"], {}, get))
            mine[key] = mark = follow_mark(view, kind)
            if waiting.get(key, ("",))[0] != mark:
                waiting[key] = (mark, time.monotonic())  # the start of this need: an earlier short one does not count
            if not kind or (kind != "ready" and seen.get(key) == mark):
                continue
            # A wait of the handoff can still resume an interrupted one, and a failed read of a pane can pass.
            if kind.startswith("refused:") or kind != "ready" and handoff_wait(view):
                if time.monotonic() - waiting[key][1] < RESUME_GRACE:
                    continue
            need.append((key, view, kind, text))
        if len(unnamed) > before:
            print(f"not followed: {len(unnamed)} more open tasks that this pane may not follow.", flush=True)
        if not mine:
            print(f"This pane may follow none of the {others} open tasks of this space. This wait ends; collect the ledger."
                  if others else "No open task of this space is left. This wait ends.")
            return
        if need and not fresh:  # tell only what holds with a new read of this terminal and of the owners
            checked = float("-inf")
            continue
        if need:
            return follow_end(data, need, {key: mark for key, mark in seen.items() if mine.get(key) == mark})
        fresh = False
        time.sleep(POLL_SECONDS)


def follow_end(data, need, seen):
    """Print the tasks that need the session, each with its next step, and the two commands that come next."""
    try:
        steps = duty_steps(data)
    except DutyRefused as exc:
        steps = {}
        print(f"No next step can be shown: {exc}.")
    print(f"Open tasks that need you: {len(need)}")
    for key, view, kind, text in need[:FOLLOW_SHOWN]:
        label = f" [{bounded(view['label'])}]" if view.get("label") else ""
        line = f"- {key} {shown(view)} {view.get('role') or 'no role'}{label}: {bounded(text, PART_CHARS)}. "
        line += "; ".join(next_steps(steps.get(key, ()), "full")) or "No next step is recorded."
        print(" ".join(line.split()))
        if kind != "ready":
            seen[key] = follow_mark(view, kind)
    if len(need) > FOLLOW_SHOWN:
        print(f"({len(need) - FOLLOW_SHOWN} more: the next --follow names them)")
    script = shlex.quote(os.path.abspath(__file__))
    print(f"Collect now: python3 {script} --collect")
    print("Then start this wait again in the background: " + follow_command(seen))


def follow_command(seen=None):
    marks = ",".join(f"{key}:{mark}" for key, mark in sorted((seen or {}).items()))
    return f"python3 {shlex.quote(os.path.abspath(__file__))} --follow" + (f" --seen {marks}" if marks else "")


def not_waited(space, me, views):
    """The running tasks of an earlier coordinator that no wait of this pane follows: their end wakes no one. Pi follows
    them by itself. A wait of one task shows as the watch record of this pane."""
    if core_harness(me) == "pi" or process_alive(follow_holder(space, me)) is not False:
        return []
    targets, folder = set(), watch_dir()
    with contextlib.suppress(OSError, TypeError):  # no pane or no record
        for entry in os.listdir(folder):
            # One damaged record (a PID out of range, a target that is no text) does not hide the others.
            with contextlib.suppress(OSError, ValueError, AttributeError, OverflowError, TypeError):
                with open(os.path.join(folder, entry), encoding="utf-8") as f:
                    record = json.load(f)
                if type(record.get("pid")) is int and record["pid"] > 1:  # 0 would test the group of this process
                    os.kill(record["pid"], 0)
                    targets.add(record.get("target"))
    return [key for key, view in views.items() if view.get("state") == "sent"
            and process_alive(view.get("watcher")) is not False and view.get("pane") not in targets
            and (view.get("owner") or {}).get("address") != me["address"]]


def collect(argv):
    o = ledger_opts(argv, ("session", "delivered"), ("collect", "peek", "json"))
    peek = bool(o.get("peek"))
    notified = set(filter(None, (o.get("delivered") or "").split(",")))  # "key:outcome" of notifications in context
    me, space = caller()
    get = cached_get()
    try:
        data = ledger_read(space)
    except LedgerError as exc:
        fail(f"{exc}. Nothing was collected.")
    tasks = data["tasks"]
    terminals = core_terminals(space)
    now = time.time()
    import handoff_attempt
    alerts = list(handoff_attempt.cleanup_alerts(space, now))
    try:
        steps, words = duty_steps(data), duty_words(data)
        if damaged := duty_damage(data):
            alerts.append(f"damaged rows of the duty book: {bounded(', '.join(damaged))}. Their next steps are not shown. "
                          "Decision: repair the file by hand; the tasks are not affected.")
    except DutyRefused as exc:
        steps, words = {}, 0
        alerts.append(f"no next step can be shown: {exc}. Decision: repair the file by hand; the tasks are not affected.")
    # Phase 1, without the lock: the checks read the live terminals and the proof files.
    checks, views, proofs, gone = {}, {}, {}, {}
    shared, ended = None, {}
    retired, retirement_chars = {}, 0
    late = set()  # blocked rows whose result came after their wait ended

    def shared_keys():
        nonlocal shared
        if shared is None:
            shared = shared_results(tasks, ended, get)
        return shared
    for key, task in tasks.items():
        if task.get("state") == "stopped":
            continue
        allowed, why = task_authority(task, me, get)
        if not allowed:
            checks[key] = ("foreign", why, "the owner of the task decides; nothing of it was read")
            continue
        view = json.loads(json.dumps(task))
        recover(view, now)
        views[key] = view
        problem, term = task_terminal(view, get=get)
        if view.get("state") == "collected":
            checks[key] = ("done", None if problem else term, None)
            continue
        absent = get(view.get("pane"))[0] == "not_found"
        if absent or (not problem and term.get("state") == "finished"):
            if not identity_complete(view, key, space):
                checks[key] = ("blocked", "the task identity is incomplete", "check the task record")
                continue
            problem = None  # the ledger proof survives the pane; never read an absent terminal
            before = fingerprint(view)
            if late_result(view, now, get, shared_keys):
                late.add(key)
            if not peek:
                gone[key] = before
                try:
                    if view.get("result") and view.get("state") != "ready":
                        shared_keys()
                    gone_update(view, now, me, shared or ())
                    if view["state"] == "stopped":
                        cause = " ".join((view.get("cause") or "no reply").splitlines())
                        line = f"Stopped {key} {view['pane']}: the terminal is gone; {bounded(cause)}."
                        cost = len(json.dumps(line))
                        if retirement_chars + cost > BASE_CHARS // 2:
                            checks[key] = ("blocked", "the terminal is gone", "collect again to stop this row")
                            continue
                        retired[key] = line
                        retirement_chars += cost
                except OSError as exc:
                    checks[key] = ("blocked", f"cannot check the result ({exc})", "check the file; the task stays open")
                    continue
        elif late_result(view, now, get, shared_keys):
            late.add(key)
        if view.get("state") == "ready":
            refusal, proof = reply_check(view, key, space, get)
            if refusal:
                checks[key] = ("blocked", *refusal[:2])
                continue
            proofs[key] = proof
        elif problem:
            checks[key] = ("blocked", problem, "nothing of this pane was read; check it with panes.py and decide")
            continue
        checks[key] = ("ok", term, None)
    unwaited = not_waited(space, me, views)
    order = sorted(views, key=lambda k: views[k].get("registered_at") or 0)
    ready_keys = [k for k in order if checks.get(k, ("",))[0] == "ok" and views[k].get("state") == "ready"]
    # A notification carries the output of ask.py, not a result file: the file of a task still comes on a page.
    how = {k: "notification" if f"{k}:{outcome_id(views[k])}" in notified and not views[k].get("result") else "collect"
           for k in ready_keys}
    too_large = []  # ready replies that do not fit on a page alone: the page names their files

    def render(page, rows_view, changed=()):
        """The page object for the replies in `page` ([(key, mode)]): the ledger rows, the replies and the text."""
        groups = {"requested": [], "done": [], "running": [],
                  "blocked": [dict(key=None, state=None, authority=False, line=line) for line in alerts]}
        on_page = dict(page)

        def add(group, key, task, line, authority=True):
            groups[group].append({"key": key, "state": task.get("state") if task else None,
                                  "outcome": outcome_id(task) if task else None, "line": line, "authority": authority})
        for key in sorted(checks, key=lambda k: (rows_view.get(k) or tasks[k]).get("registered_at") or 0):
            check, task = checks[key], rows_view.get(key) or tasks[key]
            line = f"{key} {shown(task)} {task.get('role') or 'no role'}" + (f" [{task['label']}]" if task.get("label") else "")
            if check[0] in ("blocked", "foreign"):
                add("blocked", key, task, f"{line}: {check[1]}. Decision: {check[2]}.", check[0] == "blocked")
                continue
            state, proof = task.get("state"), proof_path(task)
            missing = no_reply(task, proofs[key]) if key in proofs else None
            unread = f"no reply, read the screen ({missing})" if missing else None
            if key in changed:
                add("done", key, task, f"{line}: the task changed during this collect; collect again.")
            elif key in too_large:
                add("blocked", key, task, f"{line}: {unread or 'a reply is ready'}, but it does not fit on a page. "
                    f"Decision: read the file {bounded(proof, PATH_CHARS)}; it stays ready.")
            elif key in on_page:
                before = ((views.get(key) or {}).get("delivery") or {}).get("count")
                add("done", key, task, f"{line}: {unread or 'the reply is on this page'}"
                    + (", shown before and not acknowledged" if before else "") + f", proof {proof}.")
            elif state == "ready":
                add("done", key, task, f"{line}: {unread or 'a reply is ready'}, proof {proof}; the next page has it.")
            elif state == "collected":
                newer = any(t.get("pane") == task.get("pane") and t.get("created_ms") == task.get("created_ms")
                            and t.get("state") not in TASK_FINAL and (t.get("registered_at") or 0)
                            > (task.get("registered_at") or 0) for t in tasks.values())
                if check[1] is not None and check[1].get("state") == "live" and not newer:
                    add("done", key, task, f"{line}: collected before, proof {proof}; the pane is still open: close "
                        "it after you verify the result.")
            elif state == "requested":
                if now - (task.get("registered_at") or 0) < START_GRACE or process_alive(task.get("watcher")) is not False:
                    add("requested", key, task, f"{line}: the send is in progress.")
                else:
                    add("blocked", key, task, f"{line}: recorded, but never sent. Decision: send it one time with "
                        "herdr_watch_start, or close the pane.")
            elif state == "sent" and (alive := process_alive(task.get("watcher"))) is not False:
                if alive is None:
                    add("running", key, task, f"{line}: cannot check the watcher now. Collect again later.")
                else:
                    add("running", key, task, f"{line}: running with the agent, deadline "
                        f"{time.strftime('%H:%M:%SZ', time.gmtime(task.get('deadline') or 0))}.")
            elif state == "sent" and not task.get("watcher") and now - max(
                    task.get("registered_at") or 0, task.get("armed_at") or 0) < START_GRACE:
                add("running", key, task, f"{line}: the watcher is starting.")
            elif state == "sent":
                add("blocked", key, task, f"{line}: the watcher ended with no outcome. Decision: wait again with "
                    "herdr_watch_start wait_only (or watch.py --task with --wait-only); never send the task again.")
            elif state == "blocked":
                add("blocked", key, task, f"{line}: {task.get('cause')}. Decision: {task.get('decision')}.")
        known = {(t.get("pane"), t.get("created_ms")) for t in tasks.values()}
        if terminals is None:
            groups["blocked"].append({"key": None, "state": None, "authority": False, "line": "the terminal list of "
                                      "the space could not be read: task panes with no task record are not listed."})
        else:
            for term in terminals:
                record = core_record(term)
                if (record and core_role(term) in TASK_ROLES and term.get("address") != me["address"]
                        and (term.get("address"), term.get("created_ms")) not in known):
                    groups["blocked"].append({
                        "key": None, "state": None, "authority": record.get("owner_pane_id") == me["address"],
                        "line": f"{term.get('address')} ({term.get('name')}) {core_role(term)}: a task pane with no "
                                "task record, so no watch was armed. Decision: if it is yours, read it with "
                                "last-reply.py and close it after you verify the result."})
        hidden = 0
        omitted = []
        # Keep all retirement notices: unlike active rows they will not appear on another page.
        while len(json.dumps(groups)) + retirement_chars > BASE_CHARS:
            name = max(groups, key=lambda g: len(groups[g]))
            row = groups[name].pop()
            if peek and row["authority"] and row["key"] and row["state"] not in TASK_FINAL:
                omitted.append((name, row))
            hidden += 1
        running = [t.get("deadline") for k, t in rows_view.items() if t.get("state") == "sent"
                   and isinstance(t.get("deadline"), (int, float)) and t["deadline"] > now]
        next_check = (time.strftime("%H:%M:%SZ", time.gmtime(min([now + NEXT_CHECK_SECONDS] + running)))
                      if groups["running"] or groups["requested"] else None)
        replies, bodies = [], []
        for key, mode in page:
            task, proof = rows_view.get(key) or views[key], proofs[key]
            item = {"key": key, "outcome": outcome_id(task), "pane": bounded(task.get("pane")),
                    "name": bounded(task.get("name")), "role": bounded(task.get("role")),
                    "label": bounded(task.get("label")), "exit": (task.get("outcome") or {}).get("exit"),
                    "proof": bounded(proof["path"], PATH_CHARS), "size": proof["size"], "how": how[key],
                    "shown_before": bool((views[key].get("delivery") or {}).get("count"))}
            replies.append(item)
            bodies += ["", f"--- reply of {key} {item['pane']} ({item['name']}) {item['role']}, exit {item['exit']}"
                       + (f", no reply: {missing}" if (missing := no_reply(task, proof)) else "")
                       + (", shown before" if item["shown_before"] else "") + " ---",
                       reply_body(proof, mode, how[key] == "notification"), *next_steps(steps.get(key, ()), mode)]
        remaining = len([k for k in ready_keys if k not in on_page and k not in changed and k not in too_large])
        ack = ",".join(f"{r['key']}:{r['outcome']}" for r in replies)
        titles = (("requested", "Requested"), ("done", "Done with proof"), ("running", "Running with the agent"),
                  ("blocked", "Blocked with the decision"))
        lines = [f"Task ledger of the space {space} ({ledger_path(space)})" + (", peek: nothing changed" if peek else "")]
        for name, title in titles:
            lines.append(f"{title}: {len(groups[name])}")
            lines += [f"- {row['line']}" for row in groups[name]]
        lines.extend(line for key, line in retired.items() if key not in changed)
        if hidden:
            lines.append(f"({hidden} more rows are not shown on this page)")
        if words:
            lines.append(f"Open words with no task and no next step: {words}. Sort or close each one: duty.py list, sort, close.")
        if lost := len(missed(space)):
            lines.append(f"Typed texts with no row in the duty book: {lost}. duty.py list names them.")
        lines.append(f"Next check: {f'collect again at {next_check}' if next_check else 'none, no task runs'}")
        if unwaited:
            lines.append(f"No wait of this pane follows {len(unwaited)} running tasks of an earlier coordinator. Start in "
                         f"the background: {follow_command()}")
        if remaining:
            lines.append(f"More replies: {remaining} ready replies are not on this page; collect again for them.")
        if replies and not o.get("json"):
            lines.append(f"Acknowledge this page, then the replies count as collected: python3 {os.path.abspath(__file__)} "
                         f"--ack {ack}")
        text = "\n".join(lines + bodies)
        role = (me.get("labels") or {}).get("skill.role") or core_role(me)  # the extension gives the pre-report rule to a coordinator
        if peek and o.get("json"):  # each owner, also a terminal with no coordinator role
            # The human page is bounded. Keep compact metadata for every open wait, even past its last line:
            # a hidden task can be the only one that finishes while Pi is idle.
            for name, row in omitted:
                del row["line"]
                groups[name].append(row)
            for name, rows in groups.items():
                for row in rows:
                    key = row.get("key")
                    if not row["authority"] or not key or row["state"] in TASK_FINAL:
                        continue
                    task = views[key]
                    # A restart of the owner can collect, but has no handoff snapshot. Pi can still follow the ledger.
                    valid = checks[key][0] == "ok"
                    # An older watcher can leave a prior outcome on a re-armed sent row.
                    interrupted = valid and name == "blocked" and (row["state"] == "sent" or not row["outcome"])
                    # A claim can land during this peek without changing the reserved number.
                    if "claim_pid" in task and task.get("claim_attempt", task.get("attempt")) == task.get("attempt"):
                        row["claim_pid"] = task["claim_pid"]
                    if key in late:  # the ledger keeps the outcome that this result replaces until a collect
                        row["replaces"] = outcome_id(tasks[key])
                    row.update(pane=bounded(task.get("pane")), attempt=task.get("attempt") or 0,
                               exit=None if interrupted else (task.get("outcome") or {}).get("exit"),
                               handoff=bool(valid and handoff_wait(task) and sent_turn_known(task)
                                            and task_authority(task, me, get, handoff=True)[0]),
                               interrupted=interrupted)
        return {"space": space, "ledger": ledger_path(space), "role": role, "peek": peek, "groups": groups,
                "follow_protocol": FOLLOW_PROTOCOL, "collected": replies,
                "remaining": remaining, "hidden_rows": hidden, "next_check": next_check, "ack": ack, "text": text}

    def size(out):
        return len(json.dumps(out)) + 1  # the printed JSON line with its line end

    page = []
    for key in [] if peek else ready_keys:
        fit = next((mode for mode in ("full", "part", "path") if size(render(page + [(key, mode)], views)) <= PAGE_CHARS),
                   None)
        if fit == "full":
            page.append((key, fit))
            continue
        # The first reply that does not fit in full: its part, or only its path and size. The other ready replies
        # stay ready for the next page. A reply that does not fit on an empty page is named, not inserted.
        if fit:
            page.append((key, fit))
        elif not page:
            too_large.append(key)
            continue
        break
    changed, latest = set(), views
    if not peek:  # Phase 2, under the lock: the same checks hold, or the row is left for the next collect
        marks = {key for key, _ in page}
        prints = {key: fingerprint(tasks[key]) for key in checks if checks[key][0] == "ok"}

        def change(data):
            shared_now = shared_results(data["tasks"], ended) if shared is not None else ()
            for key, before in prints.items():
                task = data["tasks"].get(key)
                if not task or fingerprint(task) != before:
                    changed.add(key)  # another watcher, collect or acknowledgment came first
                    continue
                recover(task, now)
                if key in gone:
                    if fingerprint(task) != gone[key]:
                        changed.add(key)
                        continue
                    view = views[key]
                    if (task.get("state") != "ready" and process_alive(task.get("watcher")) is False
                            and block_gone(task, shared_now)):
                        checks[key] = ("blocked", task["cause"], task["decision"])
                        changed.add(key)  # a new row can share the file after the preview
                        continue
                    if view["state"] == "stopped":
                        task.update(state="stopped", watcher=None, stopped=view["stopped"])
                    elif view["state"] == "ready" and task["state"] != "ready":
                        task_apply_outcome(task, view["outcome"])
                elif key in late:
                    if key in shared_now:
                        changed.add(key)  # a new row can share the file after the preview
                        continue
                    task_apply_outcome(task, views[key]["outcome"])
                if key in marks:
                    oid = outcome_id(task)
                    if task.get("state") != "ready" or not oid or oid != outcome_id(views[key]):
                        changed.add(key)  # recovery under the lock did not confirm the preview
                        continue
                    count = (task.get("delivery") or {}).get("count") or 0
                    task["delivery"] = {"outcome": oid, "by": me["address"],
                                        "created_ms": me.get("created_ms"), "session": o.get("session"), "at": now,
                                        "how": how[key], "count": count + 1}
            return {key: json.loads(json.dumps(task)) for key, task in data["tasks"].items()}
        try:
            latest = ledger_update(space, change)
        except LedgerError as exc:
            fail(f"{exc}. Nothing was collected.")
        page = [(key, mode) for key, mode in page if key not in changed]
        latest = {key: latest.get(key) or views[key] for key in views}
    out = render(page, latest, changed)
    while page and size(out) > PAGE_CHARS:  # the final page: a reply that no longer fits comes on the next one
        page.pop()
        out = render(page, latest, changed)
    if o.get("json"):
        print(json.dumps(out))
    else:
        print(out["text"])


class NothingAcked(Exception):
    """The change of --ack acknowledged no item. Its argument is the list of refused items."""


def ack(argv):
    """--ack KEY:OUTCOME,...: the caller has the replies of a page. Each task whose shown outcome is still its outcome
    becomes collected, one time. A task that was not shown, or that has another outcome now, stays as it is."""
    o = ledger_opts(argv, ("ack", "session"), ("json",))
    pairs = []
    for item in filter(None, (o.get("ack") or "").split(",")):
        key, _, oid = item.partition(":")
        if not key or not oid:
            usage(f"--ack needs KEY:OUTCOME items, not {item!r}")
        pairs.append((key, oid))
    if not pairs:
        usage("--ack needs KEY:OUTCOME items")
    me, space = caller()
    get = cached_get()
    try:
        tasks = ledger_read(space)["tasks"]
    except LedgerError as exc:
        fail(f"{exc}. Nothing was acknowledged; the replies come again at the next collect.")
    allowed = {key: task_authority(tasks[key], me, get) for key, _ in pairs if key in tasks}

    def change(data):
        acked, refused = [], []
        for key, oid in pairs:
            task = data["tasks"].get(key)
            ok, why = allowed.get(key, (False, "no such task"))
            delivery = (task or {}).get("delivery") or {}
            if not task or not ok:
                refused.append({"key": key, "why": why if task else "no such task"})
            elif task.get("state") == "collected":
                refused.append({"key": key, "why": "it is collected already"})
            elif task.get("state") != "ready" or outcome_id(task) != oid or delivery.get("outcome") != oid:
                refused.append({"key": key, "why": "no collect showed this outcome; collect again"})
            else:
                task["collected"] = {"by": me["address"], "created_ms": me.get("created_ms"), "outcome": oid,
                                     "session": o.get("session"), "at": time.time(), "how": delivery.get("how")}
                task["state"] = "collected"
                acked.append(key)
        if not acked:
            raise NothingAcked(refused)  # under the lock: the ledger stays as it is, with no write and no prune
        return acked, refused
    try:
        # A call that acknowledges no item writes nothing: no authority (a retired caller, a pending candidate) takes
        # no lock, and stale outcomes leave the lock before the write.
        acked, refused = (ledger_update(space, change) if any(ok for ok, _ in allowed.values())
                          else change({"tasks": tasks}))
    except NothingAcked as exc:
        acked, refused = [], exc.args[0]
    except LedgerError as exc:
        fail(f"{exc}. Nothing was acknowledged; the replies come again at the next collect.")
    if o.get("json"):
        print(json.dumps({"acked": acked, "refused": refused}))
    else:
        print(f"acknowledged: {', '.join(acked) or 'none'}")
        for item in refused:
            print(f"not acknowledged: {item['key']}: {item['why']}")


def show(argv):
    """--show KEY: the reply of a collected task again, for a pane with authority, until the retention removes it."""
    key = ledger_opts(argv, ("show",), ()).get("show")
    me, space = caller()
    try:
        task = ledger_read(space)["tasks"].get(key)
    except LedgerError as exc:
        fail(f"{exc}. Nothing was shown.")
    if not task:
        fail(f"no task {key} in the ledger of this space (the retention removes a final task after 7 days).")
    allowed, why = task_authority(task, me)
    if not allowed:
        fail(f"task {key} is not yours to read: {why}. Nothing was shown.")
    if task.get("state") != "collected":
        fail(f"task {key} is {task.get('state')}: only a collected reply shows here; collect it with --collect.")
    try:
        proof = read_proof(task, SHOW_CHARS)
    except OSError as exc:
        fail(f"the proof file of task {key} cannot be read: {exc}")
    missing = no_reply(task, proof)
    print(f"--- reply of {key} {shown(task)} {task.get('role')}, exit {(task.get('outcome') or {}).get('exit')}, "
          + (f"no reply: {missing}, " if missing else "") + "collected ---")
    if proof["verdict"] is not None:
        print(f"verdict: {proof['verdict'] or '(no verdict line)'}")
    print(proof["text"][:SHOW_CHARS].rstrip())
    if len(proof["text"]) > SHOW_CHARS:
        print(f"[cut at {SHOW_CHARS} characters: the file {proof['path']} has the whole reply, {proof['size']} bytes]")


def stop(argv):
    key = ledger_opts(argv, ("stop",), ()).get("stop")
    me, space = caller()
    try:
        task = ledger_read(space)["tasks"].get(key)
    except LedgerError as exc:
        fail(f"{exc}. Nothing was stopped.")
    if not task:
        fail(f"no task {key} in the ledger of this space.")
    allowed, why = task_authority(task, me)
    if not allowed:
        fail(f"task {key} is not yours to stop: {why}. Nothing was stopped.")

    def change(data):
        task = data["tasks"].get(key)
        if not task or task.get("state") == "collected":
            return task, None
        watcher, task["watcher"] = task.get("watcher"), None
        if task.get("send") == "sending":
            # The stop ends a send that has no receipt yet: its delivery is not known. The turn count of the
            # registration stands for the count that the send saw, so a later wait on that turn finds this stopped
            # task. "uncertain" is no proof of the send: no card is answered for it.
            task.update(send="uncertain", sent_turn=task["reg_turn"] if isinstance(task.get("reg_turn"), int) else None)
        task.update(state="stopped", stopped={"by": me["address"], "at": time.time()})
        return dict(task), watcher
    try:
        task, watcher = ledger_update(space, change)
    except LedgerError as exc:
        fail(f"{exc}. Nothing was stopped.")
    # macOS can reuse the PID between the identity check and the signal.
    if sys.platform != "darwin" and watcher and process_alive(watcher):
        try:
            os.killpg(watcher["pid"], signal.SIGTERM)  # a watcher leads a session of its own: ask.py ends with it
        except ProcessLookupError:
            try:
                os.kill(watcher["pid"], signal.SIGTERM)  # delegate.py is the watcher of its task and leads no group
            except OSError:
                pass  # it ended meanwhile
        except OSError:
            pass
    print(f"task {key} of {shown(task or {})} is {(task or {}).get('state', 'gone')}. The pane keeps running; nothing "
          "was sent to it.")


def ledger_main(argv):
    mode = argv[0]
    if mode == "--collect":
        return collect(argv)
    if mode == "--register":
        return register(argv)
    if mode == "--task":
        return watch_task(argv)
    if mode == "--follow":
        return follow(argv)
    if mode == "--ack":
        return ack(argv)
    if mode == "--show":
        return show(argv)
    return stop(argv)


if __name__ == "__main__":
    main()

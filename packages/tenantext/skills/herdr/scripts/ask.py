#!/usr/bin/env python3
"""Send one prompt to an agent that already runs in a Herdr pane, wait until the
agent settles, then print its complete reply. One blocking call.

Usage: ask.py <pane-id-or-agent-name> (--file <prompt-file> | --text "<prompt>")
              [--timeout SECONDS] [--max-chars N]
       ask.py <pane-id-or-agent-name> --wait-only [--timeout SECONDS] [--max-chars N]
       (both forms also take --task KEY --space ID)

--wait-only sends no prompt: it waits until the pane settles and prints the last reply.
--task KEY --space ID (herdr-core, set by the watcher of watch.py --task): after the send, write the send receipt
(sent or uncertain, and the turn count) into that task of the task ledger. A failed write only prints a warning.
With --task, the send is a plain `hc send`, so the receipt comes before the reply wait (`hc wait`).

On herdr-core (a pane of the Herdr app) the target is a local, live terminal (a name or an address such as t13).
The prompt goes out one time. For agy, follow the matching transcript turn. Other agents use `hc send --wait`.
A message to the caller ends that wait early; ask.py then waits with `hc wait`, never with a second send.

Exit codes: 0 reply printed | 2 usage or bad target | 3 target is working, nothing sent
            4 target is blocked on a question or approval | 5 no turn started or no handoff proof
            6 the reply is an API error and the transcript holds no other reply
            124 timed out while the target still works (do not resend)

When the reply is an API error line, the last assistant message written after the
prompt that is not such a line is printed in its place, with a one-line note. Exit
code 0. When only an older message exists, the note ends with "; from before this prompt".
"""
import glob
import hashlib
import itertools
import json
import os
import re
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import (AGY_NOTE, CONTRACT, DISK_NOTE, PI_AGENTS, agent_info, agy_texts, assistant_texts, begin_watch,  # noqa: E402
                     AGY_REQUEST, CORE_APP_HARNESS, _agy_final, _message_text, core_record, pi_launch_file,
                     claude_core_session, claude_session_id, clip, find_agy_transcript, core_error_kind, core_get,
                     core_info, core_screen, ensure_layout, error_code, exit_codes,
                     find_pi_session, hc, herdr, herdr_app_pane, line_count, pi_disk_session, pi_turn_done,
                     handoff_refusal, read_record, refuse_handoff, require_backend, require_handoff_ready,
                     require_herdr_env, save_pi_session, say_name, saved_pi_session, screen_tail,
                     session_file, LedgerError, ledger_update, task_session_id)
from role_models_text import ACCOUNTS, quote_notice_lines  # noqa: E402

EXIT = exit_codes("ask")
NO_NEW_REPLY_LINE = CONTRACT["ask"]["no_new_reply_line"]
NO_TRANSCRIPT_LINE = CONTRACT["ask"]["no_transcript_line"]
API_ERROR_NOTE = CONTRACT["ask"]["api_error_note"]
NO_BLOCK_NOTE = CONTRACT["ask"]["no_block_note"]
# The first word of the line before the screen on exit 3 or 4, and of the line before a handoff refusal (exit 2):
# NOT_SENT, the prompt was not sent; BLOCKED (exit 4 only), the prompt was sent, then the target stopped on a
# question or an approval.
NOT_SENT = CONTRACT["ask"]["not_sent_line_prefix"]
BLOCKED = CONTRACT["ask"]["blocked_line_prefix"]
# The next step after BLOCKED where the auto-approval applies. ask.py itself answers no card.
AUTO_NOTE = ("In a space with auto-approval on, the watcher answers agy permission cards: wait with watch.py --blocked "
             "(or herdr-watch in Pi); ask.py answers none.")
# After agent_prompt_stalled, a turn can still start late, for example on the first turn of a new pane.
STALL_SECONDS = 60
# A handoff send counts as not delivered only when the target stayed idle this long after the answer of `hc send`.
UNSENT_SECONDS = 30
PI_FILE_SECONDS = 20  # herdr-core: how long ask.py searches for the Pi session file after the turn
PI_FILE_POLL = 2
# A Pi session file on disk (no Herdr status): the turn ends when the final reply is last and the file
# has not changed for this long.
QUIET_SECONDS = 5


def parse(argv):
    opts = {"timeout": 600, "max_chars": 8000, "text": None, "file": None, "wait_only": False, "task": None,
            "space": None}
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--wait-only":
            opts["wait_only"] = True
            i += 1
        elif a in ("--timeout", "--max-chars", "--text", "--file", "--task", "--space", "--handoff"):
            if i + 1 >= len(argv):
                sys.exit(__doc__)
            opts[a[2:].replace("-", "_")] = argv[i + 1]
            i += 2
        else:
            pos.append(a)
            i += 1
    prompts = bool(opts["text"]) + bool(opts["file"])
    if len(pos) != 1 or prompts != (0 if opts["wait_only"] else 1) or bool(opts["task"]) != bool(opts["space"]):
        sys.exit(__doc__)
    opts["timeout"] = int(opts["timeout"])
    opts["max_chars"] = int(opts["max_chars"])
    return pos[0], opts


API_ERROR_STARTS = ("API Error:", "Please run /login")


def is_api_error(text):
    """True when the text is the error line that the harness writes in place of a reply."""
    return text.lstrip().startswith(API_ERROR_STARTS)


def transcript_fallback(path, offset):
    """Return (text, older) for the last assistant message that is no API error line, or None.

    A message written after the prompt (transcript line `offset` and later) comes first.
    `older` is True when only a message from before the prompt exists.
    """
    new = assistant_texts(path, offset)
    for text in reversed(new):
        if not is_api_error(text):
            return text, False
    everything = assistant_texts(path)
    for text in reversed(everything[:len(everything) - len(new)]):
        if not is_api_error(text):
            return text, True
    return None


def compacted(path, start_line=0):
    """True when the transcript has a compaction after line `start_line` (0-based).

    Pi writes an entry of type `compaction`. Claude Code writes a `system` entry of subtype `compact_boundary`.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f):
                if n < start_line or "compact" not in line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if d.get("type") == "compaction" or (d.get("type") == "system" and d.get("subtype") == "compact_boundary"):
                    return True
    except OSError:
        pass
    return False


def turn_started(target, info, path, offset):
    """True when the pane works or waits on a question, or its transcript has lines after the prompt."""
    now = agent_info(target) or info
    if now.get("agent_status") in ("working", "blocked"):
        return True
    new_path = session_file(now) or path
    return bool(new_path) and line_count(new_path) > (offset if new_path == path else 0)


def wait_for_turn(target, info, path, offset, deadline, find=None):
    """After a stall, poll up to STALL_SECONDS, inside the deadline, for a turn that starts late. Never resend.

    Return (started, disk). `find()` looks for the Pi session file on disk that holds the prompt; when it
    finds one, disk is its (path, start line). Herdr can give such a pane no status, so only the file shows the turn.
    """
    end = min(deadline, time.time() + STALL_SECONDS)
    while True:
        if turn_started(target, info, path, offset):
            return True, None
        disk = find() if find else None
        if disk:
            return True, disk
        if time.time() >= end:
            return False, None
        time.sleep(2)


def follow_pi_file(path, start, deadline, current):
    """Follow a Pi session file until its turn ends. Return (state, reply).

    The turn works while the last entry after line `start` is no final reply (pi_turn_done) or the file grows.
    State "done" gives the final reply. Before it accepts the end, and at the deadline, `current()` checks that
    the file is still the session of the pane: else state "gone". State "working" means the deadline passed.
    """
    seen, since = None, time.time()
    while True:
        try:
            st = os.stat(path)
            sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            sig = None
        reply = ""
        if sig != seen:
            seen, since = sig, time.time()
        elif time.time() - since >= QUIET_SECONDS:
            reply = pi_turn_done(path, start)
        if reply or time.time() >= deadline:
            if not current():
                return "gone", None
            return ("done", reply) if reply else ("working", None)
        time.sleep(1)


def settle(target, info, path, offset, deadline, locate=None):
    """Wait until the pane settles or the deadline passes. Return (agent info, transcript, start line, new texts).

    `locate(info)` finds the transcript on disk when Herdr gives no path; it returns (path, start line) or None.
    Pi auto-compaction sets done in the middle of a turn. A done or idle status with no new assistant text
    is not the end of the turn when the transcript shows a compaction after the prompt: wait again.
    """
    while True:
        now = agent_info(target) or info
        if now.get("agent_status") == "working" and time.time() < deadline:
            remaining = max(1, int(deadline - time.time()))
            herdr("agent", "wait", info["pane_id"], "--timeout", str(remaining * 1000), timeout=remaining + 30)
            continue
        time.sleep(1)  # let the transcript flush
        now = agent_info(target) or now
        status = now.get("agent_status")
        new_path = session_file(now) or path
        start = offset if new_path == path else 0
        if not new_path and locate:
            new_path, start = locate(now) or (None, 0)
        texts = assistant_texts(new_path, start) if new_path else []
        compacting = status in ("done", "idle") and not texts and bool(new_path) and compacted(new_path, start)
        if time.time() < deadline and (status == "working" or compacting):
            continue
        return now, new_path, start, texts


def clip_line(text, max_chars=200):
    line = text.strip().splitlines()[0]
    return line if len(line) <= max_chars else line[:max_chars] + "..."


def report(info, elapsed, note):
    say = say_name(info.get("name"))
    # One line: a folder name with a line break must not start a line that a reader takes for a result.
    cwd = " ".join(str(info.get("cwd")).splitlines())
    print(f"pane={info['pane_id']}{f' say={say}' if say else ''} agent={info.get('agent')} "
          f"status={info.get('agent_status')} cwd={cwd} elapsed={int(elapsed)}s {note}".rstrip())


def print_reply(pane_id, reply, max_chars):
    print("--- reply ---")
    print(clip(reply, max_chars, head=max_chars // 4))
    record = read_record(pane_id) or {}
    if record.get("session") == "subagent" and not any(
            line.startswith("Marker: SUBAGENT_COMPLETE") for line in reply.splitlines()):
        print(NO_BLOCK_NOTE)


def read_prompt(opts):
    if opts["file"]:
        try:
            prompt = open(opts["file"], encoding="utf-8").read().strip()
        except OSError as exc:
            sys.exit(f"error: cannot read prompt file: {exc}")
    else:
        prompt = opts["text"].strip()
    if not prompt:
        sys.exit("error: the prompt is empty")
    # A role models line in a prompt of another agent must not set the role models of the target (spawn.py).
    return quote_notice_lines(prompt)


def task_receipt(opts, state, turn, session=None):
    """Write the send receipt into the task of the ledger that the watcher of this process claimed (--task): the send
    state, the turn count and, when the core gives one, the session identity of the agent (task_session_id)."""
    if not opts.get("task"):
        return

    def change(data):
        task = data["tasks"].get(opts["task"])
        if task and task.get("send") == "sending" and (task.get("watcher") or {}).get("pid") == os.getppid():
            task.update(send=state, sent_turn=turn if isinstance(turn, int) else None, sent_at=time.time(),
                        sent_session=session)
    try:
        ledger_update(opts["space"], change)
    except (LedgerError, OSError) as exc:
        print(f"warning: the send receipt of task {opts['task']} was not written: {exc}", file=sys.stderr)


def send(target, info, prompt, timeout, start):
    """Send the prompt one time. Return the error code of Herdr, or None. Exit when the prompt was not sent."""
    flags = [] if info.get("agent") in ("agy", "antigravity") else ["--wait", "--timeout", str(timeout * 1000)]
    code, data, raw = herdr("agent", "prompt", info["pane_id"], prompt, *flags, timeout=timeout + 30)
    err = error_code(data) or ("timeout" if code == 124 else None if code == 0 else "error")
    if err == "agent_blocked":
        report(agent_info(target) or info, time.time() - start, "")
        print(f"{NOT_SENT} the target became blocked. Show the screen to the user.")
        print(clip(screen_tail(target, 40), 3000))
        sys.exit(EXIT["blocked"])
    if err and err not in ("timeout", "agent_prompt_stalled"):
        print(f"error: herdr agent prompt failed: {raw[:500]}", file=sys.stderr)
        sys.exit(EXIT["usage"])
    return err


# ---------------------------------------------------------------------------
# herdr-core (a pane of the Herdr app). The target is a LOCAL, LIVE terminal, and the prompt goes out ONE time.
# ---------------------------------------------------------------------------
def core_target(found, target, exit_code):
    """(caller address, terminal, info) for a target on herdr-core. Exit with `exit_code` for a bad target."""
    mine = None  # The wait-only child of a ledger wait has no caller record (main).
    if "record" in found:
        me = herdr_app_pane(found)
        if not me:
            print(f"error: the herdr-core terminal {found['terminal']} is no local pane of the Herdr app "
                  "(no herdr.space or herdr.tab label). Nothing was sent.", file=sys.stderr)
            sys.exit(exit_code)
        mine = me.get("address") or found["terminal"]
    state, terminal = core_get(target)
    why = {"not_found": "no terminal has this name or address",
           "remote": "it is a terminal of another machine; the skill acts only on local terminals",
           "error": f"hc get failed: {str(terminal)[:300]}"}.get(state)
    if not why and terminal.get("state") != "live":
        why = f"the terminal is not live (state {terminal.get('state')})"
    info = core_info(terminal) if not why else {}
    if not why and not info.get("agent"):
        why = "the terminal hosts no agent (no status app and no spawn.py record with a harness)"
    if not why and info["pane_id"] == mine:
        why = "the target is your own terminal"
    if why:
        print(f"error: '{target}': {why}. Nothing was sent. Run panes.py to list panes.", file=sys.stderr)
        sys.exit(exit_code)
    return mine, terminal, info


def core_now(address, info):
    """The fresh info of the terminal, or None when it ended (not found or not live)."""
    state, terminal = core_get(address)
    if state == "not_found" or (state == "ok" and terminal.get("state") != "live"):
        return None
    return dict(core_info(terminal), pid=info.get("pid")) if state == "ok" else info


def core_gone(info, elapsed):
    report(dict(info, agent_status="ended"), elapsed, "")
    print(f"ENDED: the terminal {info['pane_id']} ended before the turn was done. Read its last screen with "
          f"`hc read {info['pane_id']}` and tell the user.", file=sys.stderr)
    sys.exit(EXIT["error"])


def core_timeout(info, elapsed):
    report(info, elapsed, "")
    print("TIMED OUT: the prompt was delivered and the target still works. Do not send the prompt again.")
    print(f"Wait more with `ask.py {info['pane_id']} --wait-only`, then run last-reply.py {info['pane_id']}.")
    sys.exit(EXIT["timeout"])


def core_blocked(info, elapsed, sent):
    report(dict(info, agent_status="blocked"), elapsed, "")
    if sent:
        print(f"{BLOCKED} the target stopped on a question or an approval. Show this to the user; do not answer it yourself.")
        print(AUTO_NOTE)
    else:
        print(f"{NOT_SENT} the target waits on a question or an approval. Show this to the user; do not answer it yourself.")
    print("--- screen tail ---")
    print(clip(core_screen(info["pane_id"], 40), 3000))
    sys.exit(EXIT["blocked"])


def core_send(info, prompt, deadline, start, wait=True):
    """Send once. For agy, observe the transcript separately; other agents use `hc send --wait`. With `wait` False the
    send returns when the text went in, with its turn; the next bare `hc wait` of the same caller waits for that turn
    (herdr-core keeps the turn of the last send of each caller).

    The wait object is None when the send started no turn. Exit when nothing was typed (3 or 4) or when the
    delivery is not known (2).
    """
    address = info["pane_id"]
    remaining = max(1, int(deadline - time.time()))
    args = ["send", "--json"]
    if info.get("agent") != "agy" and wait:
        args += ["--wait", "--timeout", str(remaining)]
    if info.get("agent_status") in ("idle", "done"):
        args += ["--if", info["agent_status"]]
    if info.get("agent") == "agy":
        args += ["--if-app", "antigravity"]  # the launch record alone does not prove the agent is in front
    code, data, raw = hc(*args, "--", address, prompt, timeout=remaining + 30)
    kind = core_error_kind(data)
    if code in (9, 10) or kind == "status_mismatch" or (kind and "block" in kind):
        now = core_now(address, info) or info
        if code == 9 or now.get("agent_status") == "blocked" or "block" in (kind or ""):
            core_blocked(now, time.time() - start, sent=False)
        report(now, time.time() - start, "")
        print(f"{NOT_SENT} the status of the target changed before the send; nothing was typed. Wait with "
              f"`ask.py {address} --wait-only`, then send the prompt again, or ask the user.")
        sys.exit(EXIT["busy"])
    if (code in (5, 124) or kind == "timeout" or (info.get("agent") == "agy" and code != 127
                                                   and (code or kind or not isinstance(data, dict)))):
        print(f"hc send exit {code}: delivery is uncertain. Checking the turn without sending again.", file=sys.stderr)
        return None, None  # use the pre-send turn, never a second send
    if code != 0 or not isinstance(data, dict) or kind:
        print(f"error: hc send failed (exit {code}): {raw[:500]}. The delivery is not known: read the screen "
              f"with `hc read {address}` before you send anything again.", file=sys.stderr)
        sys.exit(EXIT["usage"])
    if info.get("agent") == "agy":
        return {}, data.get("turn")  # the paste succeeded; observe_agy follows the transcript
    if not data.get("started"):
        return None, data.get("turn")  # typed, but no turn yet: core_late_start decides
    return data.get("wait") or {}, data.get("turn")


def core_late_start(info, turn0, deadline, start):
    """After a send that started no turn: wait up to STALL_SECONDS for the turn to start. Never send again.

    A program under load, or one that still loads its extensions, takes the typed prompt some seconds later.
    The turn started when the terminal works or is blocked, or when its turn count passed `turn0`.
    With no start in that time: exit 5.
    """
    address = info["pane_id"]
    end = min(deadline, time.time() + STALL_SECONDS)
    while True:
        now = core_now(address, info)
        if now is None:
            core_gone(info, time.time() - start)
        if now.get("agent_status") in ("working", "blocked"):
            return
        if isinstance(now.get("turn"), int) and isinstance(turn0, int) and now["turn"] > turn0:
            return
        if time.time() >= end:
            core_no_turn(now, time.time() - start, f"hc send started no turn, and none started in the next "
                                                   f"{STALL_SECONDS} seconds")
        time.sleep(2)


def core_no_turn(info, elapsed, why):
    report(info, elapsed, "")
    print(f"NO TURN STARTED: {why}. The prompt is not sent again. Read the screen before any other input.")
    print("--- screen tail ---")
    print(clip(core_screen(info["pane_id"], 60), 4000))
    sys.exit(EXIT["no_turn"])


def core_follow(info, wait, deadline):
    """Wait until the turn ends; never send. Return (outcome, wait object).

    outcome: "ended", "timeout" (the deadline passed and the target still works), "blocked" or "gone".
    `wait` is the wait object of `hc send --wait`, or None for a new `hc wait`. A message to the caller ends a
    wait early: one line on stderr names its sender, then the wait goes on.
    """
    address = info["pane_id"]
    while True:
        if wait is None:
            remaining = int(deadline - time.time())
            if remaining < 1:
                now = core_now(address, info)
                if now is None:
                    return "gone", {}
                state = now.get("agent_status")
                return ("blocked" if state == "blocked" else "timeout" if state == "working" else "ended"), {}
            code, data, raw = hc("wait", address, "--timeout", str(remaining), "--json", timeout=remaining + 30)
            if core_error_kind(data) == "not_found":
                return "gone", {}
            wait = data if code == 0 and isinstance(data, dict) and not core_error_kind(data) else {}
        reason, status = wait.get("reason"), wait.get("status")
        if status == "blocked":
            return "blocked", wait
        if reason == "message":
            print(f"note: a message from {wait.get('from')} ended the wait early; waiting again. "
                  "The prompt is not sent again.", file=sys.stderr)
            wait = None
            continue
        if reason == "status" and wait.get("ended") and status != "working":
            return "ended", wait
        if reason == "timeout" and time.time() < deadline - 1:
            wait = None
            continue
        # A timeout at the deadline, an exit, or an answer that is not known: the state of the terminal decides.
        now = core_now(address, info)
        if now is None:
            return "gone", wait
        state = now.get("agent_status")
        if state == "blocked":
            return "blocked", wait
        if state == "working":
            if time.time() >= deadline - 1:
                return "timeout", wait
            time.sleep(1)
            wait = None
            continue
        return "ended", wait


def core_transcript(info, prompt, start, path, offset, deadline):
    """(path, start line, from disk) of the transcript of the turn, or (None, 0, False).

    Claude Code: the session that the sessions file of the SAME pid names now; a new session (/clear, a resume)
    is read from line 0. Pi: with a prompt, the one session file on disk that holds it after the send, searched
    every PI_FILE_POLL seconds for up to PI_FILE_SECONDS, inside the deadline, while no file matches;
    without a prompt, the file that an earlier prompt saved in the record. observe_agy handles agy prompts.
    """
    if info.get("agent") == "claude":
        sid = claude_core_session(info.get("pid"))
        new_path = session_file({"agent_session": {"kind": "id", "value": sid}}) if sid else None
        if not new_path:
            return None, 0, False
        return new_path, (offset if new_path == path else 0), False
    if info.get("agent") in PI_AGENTS:
        if prompt is None:
            saved = saved_pi_session(info)
            return (saved, 0, True) if saved else (None, 0, False)
        cwds = [c for c in (info.get("cwd"), info.get("foreground_cwd")) if c]
        end = min(deadline, time.time() + PI_FILE_SECONDS)
        hit = find_pi_session(cwds, start, prompt)
        while not hit and time.time() + PI_FILE_POLL <= end:
            time.sleep(PI_FILE_POLL)  # the file can reach the disk after the core shows the end of the turn
            hit = find_pi_session(cwds, start, prompt)
        if hit:
            save_pi_session(info, hit[0])  # a later run without a prompt reads this file
            return hit[0], hit[1], True
    return None, 0, False


def observe_agy(info, prompt, start, deadline, current, screen, max_chars, *, confirmed=False, retry_missing=False):
    """Observe one submitted agy prompt on either backend. Status alone cannot identify its reply.

    A user row can precede the final planner response by minutes. Do not return a screen or an older
    reply while that row's turn is unfinished. After an uncertain send, require the input row itself.
    """
    lookup_end = min(deadline, time.time() + STALL_SECONDS)
    while True:
        now = current()
        if now is None and retry_missing:  # Herdr 1 cannot distinguish a failed lookup from a missing pane.
            remaining = deadline - time.time()
            if remaining > 0:
                time.sleep(min(PI_FILE_POLL, remaining))
                continue
        if now is None or now.get("agent") not in ("agy", "antigravity"):
            report(info, time.time() - start, "")
            print(f"ENDED: could not verify the agy pane {info['pane_id']} after the send.", file=sys.stderr)
            sys.exit(EXIT["error"])
        status = now.get("agent_status")
        hit = find_agy_transcript(start, prompt)
        replies = agy_texts(*hit) if hit else None
        elapsed = time.time() - start
        if status == "blocked" and (hit or confirmed):
            report(now, elapsed, "")
            print(f"{BLOCKED} the target stopped on a question or an approval.")
            print(AUTO_NOTE)
            print("--- screen tail ---\n" + clip(screen(), 3000))
            sys.exit(EXIT["blocked"])
        if replies and status != "working":
            report(now, elapsed, f"transcript={hit[0]}")
            print(f"{AGY_NOTE}{hit[0]}")
            reply = replies[-1]
            print_reply(now["pane_id"], reply, max_chars)
            if is_api_error(reply):
                sys.exit(EXIT["api_error"])
            return
        if time.time() >= deadline or (not hit and status != "working" and time.time() >= lookup_end):
            if hit or (confirmed and status == "working"):
                core_timeout(now, elapsed)
            report(now, elapsed, "")
            print(NO_TRANSCRIPT_LINE)
            print("--- screen tail ---\n" + clip(screen(), 4000))
            sys.exit(EXIT["reply"] if confirmed else EXIT["no_turn"])
        time.sleep(PI_FILE_POLL)


def ask_core(found, target, opts):
    prompt = None if opts["wait_only"] else read_prompt(opts)
    if prompt is not None and "record" not in found:  # Each send checks its caller (core_target, handoff_refusal).
        print(f"{NOT_SENT} no record of the calling terminal; nothing was typed.", flush=True)
        sys.exit(CONTRACT["backend"]["refusal_exit"]["ask"])
    mine, terminal, info = core_target(found, target, EXIT["usage"])
    address = info["pane_id"]
    status = info.get("agent_status")
    if prompt is not None and status == "working":
        report(info, 0, "")
        print(f"{NOT_SENT} the target works on another turn. Wait with `ask.py {address} --wait-only`, "
              "or ask the user before you interrupt it.")
        sys.exit(EXIT["busy"])
    if prompt is not None and status == "blocked":
        core_blocked(info, 0, sent=False)

    # A watch.py --task parent already shows the whole wait, also after this child exits.
    if os.environ.get("HERDR_WATCH_PARENT") != str(os.getppid()):
        labels = terminal.get("labels")
        begin_watch(address, say_name(info.get("name"), labels.get("where") if isinstance(labels, dict) else None)
                    or info.get("name"), opts["timeout"], watcher=mine)
    path = session_file(info)  # Claude Code: the transcript before the send; Pi has no path before it
    offset = line_count(path) if path and prompt is not None else 0
    start = time.time()
    deadline = start + opts["timeout"]
    turn0 = terminal.get("turn")
    if prompt is not None:
        # A ledger send writes its receipt when the text went in, not at the end of the turn: a coordinator handoff
        # waits for the receipts of the old pane before its close.
        early = bool(opts.get("task"))
        wait, sent_turn = core_send(info, prompt, deadline, start, wait=not early)
        # (None, None): the delivery is uncertain. Each other return typed the prompt.
        task_receipt(opts, "uncertain" if wait is None and sent_turn is None else "sent",
                     sent_turn if isinstance(sent_turn, int) else turn0, task_session_id(terminal))
        if info.get("agent") == "agy":
            return observe_agy(info, prompt, start, deadline, lambda: core_now(address, info),
                               lambda: core_screen(address, 60), opts["max_chars"], confirmed=wait is not None)
        turn0 = sent_turn if isinstance(sent_turn, int) else turn0
        if wait is None:
            core_late_start(info, turn0, deadline, start)
        elif early:
            wait = None  # the first `hc wait` of core_follow waits for the turn of this send
    else:
        if status == "blocked":
            core_blocked(info, 0, sent=True)
        # A wait-only run waits only for a turn that works now.
        wait = None if status == "working" else {"reason": "status", "ended": True, "status": status}

    while True:
        outcome, wait = core_follow(info, wait, deadline)
        now = core_now(address, info)
        if outcome == "gone" or now is None:
            core_gone(info, time.time() - start)
        if outcome == "blocked":
            core_blocked(now, time.time() - start, sent=True)
        if outcome == "timeout":
            core_timeout(now, time.time() - start)
        time.sleep(1)  # let the transcript flush
        new_path, new_offset, from_disk = core_transcript(now, prompt, start, path, offset, deadline)
        texts = assistant_texts(new_path, new_offset) if new_path else []
        if prompt is not None and not texts:
            moved = any(isinstance(t, int) and isinstance(turn0, int) and t > turn0
                        for t in ((wait or {}).get("turn"), now.get("turn")))
            grew = bool(new_path) and (new_path != path or line_count(new_path) > offset)
            if not moved and not grew:
                # No status change and no new transcript line: a turn can still start late. Never resend.
                end = min(deadline, time.time() + STALL_SECONDS)
                last = now  # the last known status decides at the deadline
                while time.time() < end:
                    later = core_now(address, info)
                    last = later or last
                    if later is None or later.get("agent_status") in ("working", "blocked"):
                        break
                    if isinstance(later.get("turn"), int) and isinstance(turn0, int) and later["turn"] > turn0:
                        break
                    time.sleep(2)
                else:
                    core_no_turn(now, time.time() - start, f"no status change and no new transcript line after "
                                                           f"{STALL_SECONDS} seconds")
                wait = None
                if time.time() < deadline:
                    continue
                if last.get("agent_status") == "working":
                    core_timeout(last, time.time() - start)
        if (not texts and new_path and now.get("agent_status") in ("done", "idle")
                and compacted(new_path, new_offset) and time.time() < deadline):
            time.sleep(2)  # a compaction set done in the middle of the turn: wait again
            wait = None
            continue
        break
    elapsed = time.time() - start

    if not texts:
        report(now, elapsed, "")
        if not new_path:
            print(f"{NO_TRANSCRIPT_LINE} (on herdr-core: no Claude Code sessions file for the process of the "
                  "terminal, or no single Pi session file or agy transcript that holds the prompt). "
                  "The screen tail follows.")
        else:
            print(f"{NO_NEW_REPLY_LINE}. The screen tail follows.")
        print("--- screen tail ---")
        print(clip(core_screen(address, 60), 4000))
        sys.exit(EXIT["reply"])

    report(now, elapsed, f"transcript={new_path}")
    if from_disk:
        print(f"{DISK_NOTE}{new_path}")
    reply = texts[-1]
    if is_api_error(reply):
        fallback = transcript_fallback(new_path, new_offset)
        if fallback is None:
            print("API ERROR: the reply is an API error and the transcript holds no other reply. "
                  "Read the commit of the agent, or send the prompt again in a new pane.")
            print_reply(address, reply, opts["max_chars"])
            sys.exit(EXIT["api_error"])
        print(f"{API_ERROR_NOTE} ({clip_line(reply)}); "
              "text below is the last assistant message of the transcript"
              + ("; from before this prompt" if fallback[1] else ""))
        reply = fallback[0]
    print_reply(address, reply, opts["max_chars"])


# Coordinator handoff: a send result, a status change and the last visible reply are not receipts.
# The two ask.py processes share only a file binding through the parent handoff.py.
PI_METADATA = {"custom", "usage", "label", "session_info", "model_change", "thinking_level_change"}


def claude_handoff_file(pattern):
    """The slots can link to the default folders. Distinct matches are ambiguous."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    roots = [os.path.expanduser("~/.claude"), os.environ.get("CLAUDE_CONFIG_DIR")]
    roots.extend(os.path.join(state, "claude-accounts", slot) for slot in ACCOUNTS)
    hits = [path for root in roots if root for path in glob.glob(os.path.join(glob.escape(root), pattern))]
    paths = {os.path.realpath(path) for path in hits}
    if len(paths) > 1 or (hits and all(os.path.islink(path) for path in hits)):
        raise ValueError  # A link to a folder is fine, but do not follow a redirected transcript.
    return next(iter(paths), None)


def claude_handoff_session(pid):
    if type(pid) is not int or pid <= 0:
        return None
    path = claude_handoff_file(f"sessions/{pid}.json")
    return claude_session_id(path) if path else None


def handoff_receiver(found, pane, harness, sid, pinned_path=None):
    """Return the launch identity, live state and transcript path. Never search by prompt."""
    core = found["backend"] == "core"
    owner = found["terminal"] if core else os.environ["HERDR_PANE_ID"]
    if core:
        status, target = core_get(pane)
        if status != "ok" or not herdr_app_pane(found):
            raise ValueError
        space = found["space"]
    else:
        target = agent_info(pane, timeout=20)
        space = os.environ["HERDR_WORKSPACE_ID"]
    return receiver_identity(core, target, owner, space, pane, harness, sid, pinned_path)


def receiver_identity(core, target, owner, space, pane, harness, sid, pinned_path):
    """Check an observed target. Recovery supplies a caller-free snapshot instead of asking the CLI."""
    record = read_record(pane)
    if (not record or owner == pane or record["pane_id"] != pane or record["owner_pane_id"] != owner
            or record["role"] != "coordinator" or record["session"] != "primary" or record["harness"] != harness):
        raise ValueError
    if core:
        if (target["state"] != "live" or target["address"] != pane
                or target["name"] != record["name"] or target["parent"] != owner or core_record(target) != record
                or target["labels"]["herdr.space"] != space or record["workspace_id"] != space
                or target["labels"]["skill.role"] != "coordinator"):
            raise ValueError
        app, state = target["status"]["app"], target["status"]["state"]
        generation = target["created_ms"]
        session = {}
    else:
        if not target or target["pane_id"] != pane or record["workspace_id"] != space:
            raise ValueError
        app, state = target["agent"], target["agent_status"]
        generation = None
        session = target.get("agent_session") or {}
    pid = target["pid"]
    if not pid or CORE_APP_HARNESS.get(app, app) != harness:
        raise ValueError

    if harness == "pi":
        # After the first match, never rediscover a different file by name. A live report still wins
        # so that a session change fails the file identity check.
        path = session.get("value") if session.get("kind") == "path" else pinned_path
        if not path:
            path = pi_launch_file(record["cwd"], sid)
    elif harness == "agy":
        from role_set import agy_transcript
        path = agy_transcript(target if core else dict(pid=pid, foreground={"pid": pid}))
        if not path:  # agy has already completed its role turn.
            raise FileNotFoundError
        sid = path
    else:
        if core:
            sid = claude_handoff_session(pid)
            if not sid:
                pid = (target.get("foreground") or {}).get("pid")
                sid = claude_handoff_session(pid)
        elif session.get("kind") in ("id", "path"):
            sid = session["value"]
        else:
            raise FileNotFoundError
        if session.get("kind") == "path":
            path = sid
        elif sid and re.fullmatch(r"[A-Za-z0-9-]+", sid):
            path = claude_handoff_file(f"projects/*/{sid}.jsonl")
        else:
            raise FileNotFoundError
    if path and not os.path.isabs(path):
        raise ValueError
    identity = dict(pane=pane, owner=owner, name=record["name"], created=record["created_at_epoch"],
                    generation=generation, pid=pid, app=app, sid=sid)
    return identity, state, path


def open_transcript(path, flags):
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


def handoff_snapshot(path):
    if not path:
        return None, b"", False
    try:
        f = open(path, "rb", opener=open_transcript)
    except FileNotFoundError:
        return None, b"", False
    with f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError
        data = f.read(st.st_size)
        after = os.stat(path, follow_symlinks=False)
        if not os.path.samestat(st, after) or len(data) != st.st_size or after.st_size < st.st_size:
            raise ValueError
        growing = after.st_size > st.st_size
        if not growing and st.st_ctime_ns != after.st_ctime_ns:
            raise ValueError
        return (path, st.st_dev, st.st_ino), data, growing


def handoff_binding(receiver, file, data):
    """Pin the exact transcript bytes through the final acceptance, not just its last entry ID."""
    digest = hashlib.sha256(json.dumps([receiver, file]).encode() + data).hexdigest()
    return [file[0], len(data), digest]


def exact_input(content, prompt, sender, harness):
    if isinstance(content, list) and len(content) == 1 and content[0]["type"] == "text":
        content = content[0]["text"]
    if sender and isinstance(content, str):
        paste = None
        if harness == "claude":
            # Claude records a paste alone or with two leading newlines and one trailing newline.
            paste = re.fullmatch(r'(\n\n)?<pasted_content id="([a-zA-Z0-9]{4})">\n(.*)\n</pasted_content id="\2">(?(1)\n)',
                                 content, re.S)
            if paste:
                content = paste[3]
        tag = re.fullmatch(r'<hc from="' + re.escape(sender) + r'(?: [^"<>]+)?">(.*)</hc>', content, re.S)
        if tag:
            content = tag[1]
        elif paste:
            return False
    if isinstance(prompt, bytes):  # Recovery stores only the digest of the complete work input.
        return isinstance(content, str) and hashlib.sha256(content.encode()).digest() == prompt
    return content == prompt


def agy_full_row(row, path, index):
    """Use the same line and step, not a search for a matching request elsewhere in the full log."""
    sibling = os.path.join(os.path.dirname(path), "transcript_full.jsonl")
    with open(sibling, "rb", opener=open_transcript) as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError
        line = next(itertools.islice(f, index, None), b"")
    if not line.endswith(b"\n"):
        raise FileNotFoundError  # The full log can lag the compact log.
    full = json.loads(line)
    if (type(row.get("step_index")) is not int or not row.get("created_at")
            or any(full[key] != row[key] for key in ("type", "step_index", "created_at", "source", "status"))):
        raise ValueError
    raw = full["content"].encode()
    marker = f"\n<truncated {len(raw) - 4096} bytes>\n"
    compact = raw[:2048].decode(errors="replace") + marker + raw[-2048:].decode(errors="replace")
    if len(raw) <= 4096 or row["content"] != compact:
        raise ValueError
    return full


def agy_input(row, path, index):
    """Remove only the agy request envelope. Metadata outside it is not input."""
    if "content" in (row.get("truncated_fields") or []):
        row = agy_full_row(row, path, index)
    content = row["content"]
    wrapped = AGY_REQUEST.match(content)
    if wrapped:
        suffix = content[wrapped.end():].strip()
        if suffix and not suffix.startswith(("<ADDITIONAL_METADATA>", "<USER_SETTINGS_CHANGE>")):
            raise ValueError
        content = wrapped[1]
        if content.startswith("\n") and content.endswith("\n"):
            content = content[1:-1]
    if row.get("status", "DONE") != "DONE" or "content" in (row.get("truncated_fields") or []):
        raise ValueError
    return content


# Claude Code runs a local command (for example /effort) in its own screen: it starts no turn. It writes these rows for it.
# The row of a skill command starts with <command-message> and is an input of the model, so it does not match.
# contract.json has the forms, because the goal hooks of the kit read them too. `input_fields`: fields of
# a row that a person, another agent or a tool gave.
LOCAL_ROWS = {name: re.compile(form) for name, form in CONTRACT["local_command"]["rows"].items()}
INPUT_FIELDS = tuple(CONTRACT["local_command"]["input_fields"])


def local_row(row):
    """The key of LOCAL_ROWS for a row that Claude Code wrote for a local command, else None."""
    content = row["message"]["content"] if row["type"] == "user" else None
    if not isinstance(content, str) or any(row.get(field) for field in INPUT_FIELDS):
        return None
    kind = next((name for name, form in LOCAL_ROWS.items() if form.fullmatch(content)), None)
    return kind if bool(row.get("isMeta")) == (kind == "caveat") else None


def local_only(data, offset, request):
    """True when the rows after `offset` hold one or more complete local commands (a command row, then its output row)
    and no other input, turn or queued prompt, and the request ID is in none of them. Each row that this code does not
    know gives False."""
    rest = data[offset:]
    if not rest.endswith(b"\n") or request.encode() in rest:
        return False
    last = None
    for row in map(json.loads, rest.splitlines()):
        kind = row["type"]
        if kind == "queue-operation":
            return False
        if ("uuid" not in row and kind not in ("user", "assistant")
                or kind == "system" and row.get("subtype") != "compact_boundary"):
            continue
        last, before = local_row(row), last
        if not last or (last == "output") != (before == "command"):
            return False
    return last == "output"


def empty_input(pane):
    """True only when a complete read of the screen shows the input box of Claude Code with no text in it. A text that
    was pasted and not submitted, a suggestion, a picker or a dialog in place of the box gives False."""
    from role_set import input_area
    code, data, _ = hc("read", pane, "--json", timeout=20)
    return (code == 0 and isinstance(data, dict) and data.get("complete") is True and isinstance(data.get("text"), str)
            and input_area(data["text"]) == ("❯", False))


def core_turn(pane):
    """The count of ended turns of the terminal, or None."""
    state, target = core_get(pane)
    turn = target.get("turn") if state == "ok" else None
    return turn if type(turn) is int else None


# The refusals of `hc send` before it types a byte, with their exit code.
SEND_REFUSALS = {"blocked": 9, "status_mismatch": 10, "draft_held": 12}


def handoff_turn(data, offset, harness, prompt, sender, work, sid):
    """Match the first new user input. Only linked metadata may separate acceptance and work."""
    pi, agy = harness == "pi", harness == "agy"
    parent, seen, turn = None, set(), set()
    received, reply = False, ""
    position = 0
    for index, line in enumerate(data.splitlines(keepends=True)):
        if not line.endswith(b"\n"):
            break
        row = json.loads(line)
        kind = row["type"]
        position += len(line)
        if pi and position == len(line):
            if kind != "session" or row["id"] != sid:
                raise ValueError
            continue
        if agy:
            if position <= offset:
                continue
            if kind == "PLANNER_RESPONSE" and received:
                reply = row["content"] if _agy_final(row) and not row.get("truncated_fields") else ""
            if kind != "USER_INPUT":
                if work and kind == "PLANNER_RESPONSE":
                    raise ValueError
                continue
            content = agy_input(row, sid, index)
        else:
            if not pi and "uuid" not in row and "parentUuid" not in row and kind not in ("user", "assistant"):
                continue  # Claude Code bookkeeping outside the conversation tree.
            key = row["id" if pi else "uuid"]
            if not isinstance(key, str) or not key or key in seen or row.get("isSidechain"):
                raise ValueError
            link = row["parentId" if pi else "parentUuid"]
            if position > offset and (work or received):
                # Claude tool results can share a parent with attachments. They must still descend
                # from the start input. After the final reply, only a linear continuation counts.
                if link != parent and (pi or work or reply or link not in turn):
                    raise ValueError
            seen.add(key)
            parent = key
            if position <= offset:
                continue
            if received:
                turn.add(key)
            if pi:
                if kind in PI_METADATA or (kind == "custom_message" and not work and not reply):
                    continue
                if kind != "message":
                    raise ValueError
                msg = row["message"]
                role = msg["role"]
                if role == "system":
                    continue
                final = msg.get("stopReason") == "stop"
            else:
                if row.get("subtype") == "compact_boundary":
                    raise ValueError
                if kind not in ("user", "assistant"):
                    continue
                msg = row["message"]
                role = msg["role"]
                if role != kind:
                    raise ValueError
                final = not row.get("isApiErrorMessage") and msg.get("stop_reason") in (None, "end_turn")
            content = msg["content"]
            if role != "user":
                if work:
                    raise ValueError
                tools = isinstance(content, list) and any(b["type"] in ("toolCall", "tool_use") for b in content)
                reply = _message_text(content) if received and role == "assistant" and final and not tools else ""
                continue
            if not pi:
                if not work and isinstance(content, list) and content and all(b["type"] == "tool_result" for b in content):
                    reply = ""
                    continue
                # Claude Code writes some rows itself as a user row with isMeta, for example the text of a loaded skill
                # or a picture that a tool read. Before the work prompt such a row is no input of a person.
                if (not work and row.get("isMeta")
                        and not (row.get("isCompactSummary") or row.get("isVisibleInTranscriptOnly")
                                 or "toolUseResult" in row)):
                    reply = ""
                    continue
                if work and local_row(row):
                    continue  # A local command between the acceptance and the work is no input of the model.
                if (row.get("isMeta") or row.get("isCompactSummary") or row.get("isVisibleInTranscriptOnly")
                        or "toolUseResult" in row):
                    raise ValueError
        if received or not exact_input(content, prompt, sender, harness):
            raise ValueError  # Never skip another input to find this request later in the file.
        if work:
            return True, ""
        received = True
        turn.add(parent)
    return received, reply.strip()


def ask_handoff(found, pane, opts):
    """Private handoff protocol. Never return a screen, a prompt or a fallback reply."""
    try:
        harness, sid, pin = json.loads(opts["handoff"])
        if pin is not None and (not isinstance(pin, list) or len(pin) != 3 or not os.path.isabs(pin[0])
                                or type(pin[1]) is not int or pin[1] <= 0):
            raise ValueError
    except (TypeError, ValueError):
        sys.exit(EXIT["usage"])
    work = pin is not None
    prompt = read_prompt(opts)
    request = re.match(r"Request ([0-9a-f]{32})\. ", prompt)
    if (not request or harness not in ("pi", "claude", "agy")
            or (harness == "pi" and (not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f]{32}", sid)))):
        sys.exit(EXIT["usage"])
    core = found["backend"] == "core"
    if not core:
        require_herdr_env()
    sender = found["terminal"] if core else None
    again = False
    if work:
        # The retired sender may deliver only the exact committed work request, not an arbitrary --handoff.
        import handoff_attempt as attempts
        try:
            key = request[1]
            data = json.loads(attempts.index_path(key).read_bytes())
            if (data["attempt"] != key or data["phase"] != "sending" or data["requires_commit"] is not True
                    or data["backend"] != found["backend"] or data["candidate"]["pane"] != pane
                    or data["old"]["pane"] != (sender or os.environ["HERDR_PANE_ID"])
                    or data["pin"] != pin or data["work_digest"] != hashlib.sha256(prompt.encode()).hexdigest()
                    or attempts.journal(data) != ("recorded", None, "committed")):
                raise ValueError
            again = data.get("resend") is True  # The driver saves this before its second send.
        except attempts.BAD_DATA:
            sys.exit(EXIT["usage"])
    else:
        require_handoff_ready(found, "ask")
    path = pin[0] if work else None
    start = time.monotonic()
    deadline = start + opts["timeout"]

    def finish(reason, receipt=None, code=EXIT["no_turn"]):
        print(json.dumps([pane, request[1], reason, receipt, path]))
        sys.exit(code)

    def stable_snapshot(receiver=None, file=None, before=b""):
        nonlocal path
        while True:
            current, state, path = handoff_receiver(found, pane, harness, sid, path)
            new_file, data, growing = handoff_snapshot(path)
            if (receiver and current != receiver) or (file and new_file != file) or not data.startswith(before):
                finish("changed receiver or transcript")
            if work and not before and (not new_file or handoff_binding(current, new_file, data[:pin[1]]) != pin):
                finish("missing or changed acceptance transcript")
            if not growing:
                return current, state, new_file, data
            # Never parse an unstable read. Keep the same receiver and file across retries.
            receiver, file = current, new_file
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                finish("incomplete transcript")
            time.sleep(min(PI_FILE_POLL, remaining))

    try:
        receiver, state, file, before = stable_snapshot()
        if before and not before.endswith(b"\n"):
            finish("incomplete transcript")
        if state not in ("done", "idle"):
            finish("turn still working" if state == "working" else "no turn: receiver not ready")
        offset = len(before)
        if work:
            offset = pin[1]
            if handoff_turn(before, offset, harness, prompt, sender, work, receiver["sid"])[0]:
                finish("work input already present")
        if again and not (core and harness == "claude" and local_only(before, offset, request[1]) and empty_input(pane)):
            finish("the first send is uncertain")  # The proof of the first run must still hold. Nothing was sent.

        # A lost CLI reply can follow a successful paste. Observe the same request even after a timeout.
        held = unsent = False
        if core:
            turn = core_turn(pane)
            code, result, _ = hc("send", "--json", "--if", state, "--if-app", receiver["app"], "--", pane, prompt,
                                 timeout=opts["timeout"] + 30)
            held = code == 124 or (isinstance(result, dict) and result.get("hold_reason") == "draft")
            # Only a clear answer with no started turn, or a refusal before the typing, can prove a lost send. After a
            # timeout or a lost answer the core can still type.
            kind = core_error_kind(result)
            unsent = (harness == "claude" and work and turn is not None and isinstance(result, dict)
                      and (SEND_REFUSALS.get(kind) == code if kind else code == 0 and result.get("started") is False))
        else:
            herdr("agent", "prompt", pane, prompt, timeout=opts["timeout"] + 30)
        answered = time.monotonic()
        input_seen = False
        while True:
            _, state, file, data = stable_snapshot(receiver, file, before)
            unsent = unsent and state in ("idle", "done")  # One look at a turn makes the send uncertain for good.
            try:
                received, reply = handoff_turn(data, offset, harness, prompt, sender, work, receiver["sid"])
            except FileNotFoundError:  # A compact agy input is visible, but its full row can lag.
                input_seen = True
                received, reply = False, ""
            # An unfinished line can also be input. Only a complete, exact match proves receipt.
            input_seen = input_seen or received or (len(data) > offset and not data.endswith(b"\n"))
            remaining = deadline - time.monotonic()
            if received and work:  # Later writes or read errors cannot undo delivery.
                if state == "working" and remaining <= 0:
                    finish("received", pin, EXIT["timeout"])
                if state == "blocked":
                    finish("question", pin, EXIT["blocked"])
                finish("received", pin, EXIT["reply"])
            if not work and reply and state in ("idle", "done") and data.endswith(b"\n"):
                # The first nonblank line of the final reply (the reply is stripped) starts with the marker; the next
                # character is no letter, digit, "-" or "_", and a letter or digit follows on that line. Later lines do
                # not count.
                marker = CONTRACT["handoff"]["accepted_marker"]
                if not re.match(re.escape(marker) + r"(?![\w-])[^\r\n]*?[^\W_]", reply):
                    finish("no marker")
                if harness == "pi":
                    save_pi_session({"pane_id": pane}, path)
                finish("accepted", handoff_binding(receiver, file, data), EXIT["reply"])
            stalled = not received and state != "working" and time.monotonic() - start >= STALL_SECONDS
            if remaining <= 0 or stalled or (not work and state == "blocked"):
                if not file:
                    finish("no transcript")
                unsent = unsent and not input_seen and local_only(data, offset, request[1])
                wait = answered + UNSENT_SECONDS - time.monotonic()
                if unsent and wait > 0:  # `hc send` can wait for a draft and type late: the row can still come.
                    time.sleep(min(PI_FILE_POLL, wait))
                    continue
                if unsent and empty_input(pane) and core_turn(pane) == turn:
                    # The turn count moves when a turn ends, so a short turn between two looks shows here too. A last
                    # look at the transcript: a prompt that came during these reads makes the send uncertain.
                    _, state, _, last = stable_snapshot(receiver, file, data)
                    if state in ("idle", "done") and local_only(last, offset, request[1]):
                        finish(CONTRACT["ask"]["exit"]["no_turn"]["handoff_not_delivered"])
                if held and not input_seen:
                    finish(CONTRACT["ask"]["exit"]["no_turn"]["handoff_hold"])
                if state == "working":
                    finish("turn still working")
                finish("no marker" if received else "no turn")
            time.sleep(min(PI_FILE_POLL, remaining))
    except FileNotFoundError:
        finish("no transcript")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        finish("ambiguous transcript or receiver")


def main():
    # The wait-only child of a ledger wait (watch.py --task) can outlive the terminal of its coordinator, or live below
    # process 1: its parent checked the caller at its start, so the child takes herdr-core and reads no caller.
    target, opts = parse(sys.argv[1:])
    child = os.environ.get("HERDR_WATCH_PARENT") == str(os.getppid()) and opts["wait_only"]
    found = {"backend": "core"} if child else require_backend("ask", core=True)
    if "handoff" in opts:
        if opts["wait_only"] or opts["task"]:
            sys.exit(EXIT["usage"])
        return ask_handoff(found, target, opts)
    if not opts["wait_only"]:
        refusal = handoff_refusal(found)
        if refusal:
            # A watcher and delegate.py read this line: nothing was sent, so a handoff names the task in its work prompt.
            print(f"{NOT_SENT} a handoff retired this sender or is pending; nothing was typed.", flush=True)
            refuse_handoff(refusal, "ask")
    if found["backend"] == "core":
        return ask_core(found, target, opts)
    require_herdr_env()
    ensure_layout(quiet=False)
    prompt = None if opts["wait_only"] else read_prompt(opts)

    info = agent_info(target)
    if not info:
        print(f"error: '{target}' is not a pane that hosts an agent. Run panes.py to list panes.", file=sys.stderr)
        sys.exit(EXIT["usage"])
    if info["pane_id"] == os.environ.get("HERDR_PANE_ID"):
        print("error: the target is your own pane.", file=sys.stderr)
        sys.exit(EXIT["usage"])
    status = info.get("agent_status") if prompt is not None else None
    if status == "working":
        report(info, 0, "")
        print(f"{NOT_SENT} the target works on another turn. Wait with "
              f"`herdr agent wait {info['pane_id']} --timeout 600000`, or ask the user before you interrupt it.")
        sys.exit(EXIT["busy"])
    if status == "blocked":
        report(info, 0, "")
        print(f"{NOT_SENT} the target waits on a question or an approval. Show this to the user; do not answer it yourself.")
        print("--- screen tail ---")
        print(clip(screen_tail(target, 40), 3000))
        sys.exit(EXIT["blocked"])

    # The record names the wait in the Claude Code panel and the agy status line. It is written before the start, so its I/O never shortens the wait.
    begin_watch(info["pane_id"], say_name(info.get("name")) or info.get("name"), opts["timeout"],
                watcher=os.environ.get("HERDR_PANE_ID"))
    path = session_file(info)
    # A wait-only run reads the whole transcript: its reply is the last one, also from a turn that started earlier.
    offset = line_count(path) if path and prompt is not None else 0
    start = time.time()
    deadline = start + opts["timeout"]
    err = None if prompt is None else send(target, info, prompt, opts["timeout"], start)

    if prompt is not None and info.get("agent") in ("agy", "antigravity"):
        return observe_agy(info, prompt, start, deadline, lambda: agent_info(info["pane_id"]),
                           lambda: screen_tail(info["pane_id"], 60), opts["max_chars"],
                           confirmed=err is None, retry_missing=True)

    # A timeout or a stall does not prove failure. Poll the state; never resend.
    disk = None
    if err == "agent_prompt_stalled":
        # A Pi pane with no path from Herdr: the session file on disk that holds the prompt shows the turn.
        find = (lambda: pi_disk_session(agent_info(target) or info, prompt, start)) if not path else None
        started, disk = wait_for_turn(target, info, path, offset, deadline, find=find)
        if started:
            err = None  # the turn started late: wait for it as for any turn
    # Without a path from Herdr, a Pi pane's own session file on disk can hold the reply. See pi_disk_session.
    # A stalled turn gets no locator: a file of another pane must not hide the NO TURN STARTED output.
    locate = (lambda now: disk or pi_disk_session(now, prompt, start)) if err is None else None
    now, new_path, offset, texts = settle(target, info, path, offset, deadline, locate=locate)
    from_disk = bool(new_path) and not path and not session_file(now)
    if from_disk and prompt is not None:
        save_pi_session(now, new_path)  # a later run without a prompt reads this file
    status = now.get("agent_status")
    working_on_disk = False
    if from_disk and status not in ("working", "blocked"):
        # Herdr gives no status of a turn in a file on disk (the pane can show idle): follow the file to its end.
        # The file must stay the session of the same pane by the rule that found it: no other file, no resend.
        pane_id, found = now["pane_id"], (new_path, offset)

        def current():
            fresh = agent_info(target)
            return bool(fresh) and fresh.get("pane_id") == pane_id and pi_disk_session(fresh, prompt, start) == found
        state, reply = follow_pi_file(new_path, offset, deadline, current)
        now = agent_info(target) or now
        working_on_disk = state == "working"
        texts = [reply] if reply else []  # the message that ended the turn is the reply
        if state == "gone":
            new_path, from_disk = None, False  # NO TRANSCRIPT PATH and the screen tail
    elapsed = time.time() - start

    if status == "working" or working_on_disk:
        report(now, elapsed, f"transcript={new_path}" if working_on_disk else "")
        print("TIMED OUT: the prompt was delivered and the target still works. Do not send the prompt again.")
        if working_on_disk:
            print(f"Wait more with `ask.py {now['pane_id']} --wait-only`; it follows the same session file.")
        else:
            print(f"Wait more with `herdr agent wait {now['pane_id']} --timeout 600000`, "
                  f"then run last-reply.py {now['pane_id']}.")
        sys.exit(EXIT["timeout"])
    if status == "blocked":
        report(now, elapsed, "")
        print(f"{BLOCKED} the target stopped on a question or an approval. Show this to the user; do not answer it yourself.")
        print(AUTO_NOTE)
        print("--- screen tail ---")
        print(clip(screen_tail(target, 40), 3000))
        sys.exit(EXIT["blocked"])
    if not texts:
        report(now, elapsed, "")
        if err == "agent_prompt_stalled":
            print(f"NO TURN STARTED: Herdr wrote the prompt but saw no activity, also after {STALL_SECONDS} seconds more. "
                  "Read the screen before any other input.")
        elif not new_path:
            # Herdr knows the transcript only from the reporter of the harness; without it, or without the socket, no reply is readable.
            print(f"{NO_TRANSCRIPT_LINE} (is the Herdr integration for the harness installed, or does the pane run without HERDR_SOCKET_PATH?). The screen tail follows.")
        else:
            print(f"{NO_NEW_REPLY_LINE}. The screen tail follows.")
        print("--- screen tail ---")
        print(clip(screen_tail(target, 60), 4000))
        sys.exit(EXIT["no_turn"] if err == "agent_prompt_stalled" else EXIT["reply"])

    report(now, elapsed, f"transcript={new_path}")
    if from_disk:
        print(f"{DISK_NOTE}{new_path}")
    reply = texts[-1]
    if is_api_error(reply):
        fallback = transcript_fallback(new_path, offset)
        if fallback is None:
            print("API ERROR: the reply is an API error and the transcript holds no other reply. "
                  "Read the commit of the agent, or send the prompt again in a new pane.")
            print_reply(now["pane_id"], reply, opts["max_chars"])
            sys.exit(EXIT["api_error"])
        print(f"{API_ERROR_NOTE} ({clip_line(reply)}); "
              "text below is the last assistant message of the transcript"
              + ("; from before this prompt" if fallback[1] else ""))
        reply = fallback[0]
    print_reply(now["pane_id"], reply, opts["max_chars"])


if __name__ == "__main__":
    main()

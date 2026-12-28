"""Shared helpers for the herdr skill scripts. Standard library only."""
import atexit
import contextlib
import datetime
import glob
import hashlib
import json
import os
import pathlib
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
import uuid


HERDR_TIMEOUT = 30


def herdr(*args, timeout=HERDR_TIMEOUT):
    """Run the herdr CLI. Return (exit_code, parsed_json_or_None, raw_text)."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        sys.exit("error: herdr CLI not found in PATH")
    except subprocess.TimeoutExpired:
        return 124, None, "herdr call exceeded the local timeout"
    raw = (p.stdout or "").strip() or (p.stderr or "").strip()
    data = None
    for chunk in (p.stdout, p.stderr):
        chunk = (chunk or "").strip()
        if chunk.startswith("{"):
            try:
                data = json.loads(chunk)
                break
            except json.JSONDecodeError:
                pass
    return p.returncode, data, raw


# ---------------------------------------------------------------------------
# The backend: Herdr 1 (`herdr`) or herdr-core (`herdr-core`, with the Herdr app `herdr-app`).
# See the `backend` entry of contract.json.
# ---------------------------------------------------------------------------
def _run_json(argv, timeout, not_started=127):
    """Run a CLI with no shell and no stdin. Return (exit_code, parsed_json_or_None, raw_text); 127 when it is missing.

    `not_started` is the exit code for a program that certainly did not start (see hc)."""
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except OSError as exc:  # missing, not executable, or a broken file (for example ENOEXEC): the candidate fails
        # Only a failed exec names the file; an OSError of a read or a wait after the start has no filename.
        return not_started if exc.filename else 127, None, f"{os.path.basename(argv[0])} not found"
    except subprocess.TimeoutExpired:
        return 124, None, f"{os.path.basename(argv[0])} call exceeded the local timeout"
    raw = (p.stdout or "").strip() or (p.stderr or "").strip()
    data = None
    for chunk in (p.stdout, p.stderr):
        chunk = (chunk or "").strip()
        if chunk.startswith(("{", "[")):
            try:
                data = json.loads(chunk)
                break
            except json.JSONDecodeError:
                pass
    return p.returncode, data, raw


def hc_command(path=None):
    """The herdr-core CLI: `herdr-core`, else its link `hc`. None when neither is in PATH (`path`: another PATH)."""
    return shutil.which("herdr-core", path=path) or shutil.which("hc", path=path)


def hc(*args, timeout=30, not_started=127):
    """Run the herdr-core CLI (`herdr-core`, else `hc`) with no stdin, the only helper for it.

    Return (exit_code, parsed_json_or_None, raw_text). 127: the CLI is missing or cannot run. 124: the call
    passed `timeout` seconds. Each call has a finite timeout (default 30 s). The JSON is the first of stdout,
    stderr that starts with "{" or "["; a caller checks exit_code before it trusts the data. 127 also stands for an
    OSError after the CLI started: a caller that must tell the two apart gives another value for `not_started`, the
    code for a CLI that certainly did not start.
    """
    cmd = hc_command()
    if not cmd:
        return not_started, None, "herdr-core not found in PATH"
    return _run_json([cmd, *args], timeout, not_started)


def app(*args, timeout=30):
    """Run the Herdr app CLI `herdr-app`. Return (exit_code, parsed_json_or_None, raw_text); 127 when it is missing."""
    cmd = shutil.which("herdr-app")
    if not cmd:
        return 127, None, "herdr-app not found in PATH"
    return _run_json([cmd, *args], timeout)


def parent_pid(pid):
    """The parent pid of a process, or None."""
    if sys.platform == "darwin":
        info = _mac_process(pid)
        if info:
            return info[0]  # Do not depend on a working ps to verify the caller of a failed job scan.
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            # Field 2 (the command) is in parentheses and can hold spaces; field 4 is the parent pid.
            return int(f.read().rsplit(")", 1)[1].split()[1])
    except FileNotFoundError:
        if os.path.isdir("/proc"):
            return None  # the process is gone
    except (OSError, ValueError, IndexError):
        return None
    # No /proc (macOS): ask ps. /bin/ps first, so a PATH with no system folder still finds it.
    ps = "/bin/ps" if os.path.isfile("/bin/ps") and os.access("/bin/ps", os.X_OK) else "ps"
    code, _, raw = _run_json([ps, "-o", "ppid=", "-p", str(pid)], 5)
    try:
        return int(raw.strip()) if code == 0 else None
    except ValueError:
        return None


def descends_from(root, pid=None):
    """True when the process `pid` (default: this process) is `root` or a descendant of it."""
    if not isinstance(root, int) or isinstance(root, bool) or root <= 1:
        return False
    pid = os.getpid() if pid is None else pid
    seen = set()
    while isinstance(pid, int) and pid > 1 and pid not in seen:
        if pid == root:
            return True
        seen.add(pid)
        pid = parent_pid(pid)
    return False


def _core_candidate(terminal, pid=None):
    """(ok, why, record) for the herdr-core terminal `terminal`. `pid`: see detect_backend."""
    if terminal.startswith("-"):
        return False, "HC_TERMINAL_ID is not a terminal address", None
    code, data, raw = hc("get", terminal, "--json", timeout=15)
    if code == 127:
        return False, "no herdr-core command", None
    if code != 0 or not isinstance(data, dict) or data.get("error"):
        return False, f"herdr-core get failed (exit {code})", None
    if data.get("state") != "live":
        return False, "the terminal is not live", None
    if not descends_from(data.get("pid"), pid):
        return False, "this process does not descend from the terminal", None
    return True, "valid", data


def herdr1_processes(pane):
    """(the `process_info` of a Herdr 1 pane, "") or ({}, why)."""
    code, data, raw = _run_json(["herdr", "pane", "process-info", "--pane", pane], 15)
    if code != 0 or not isinstance(data, dict) or error_code(data):
        return {}, error_code(data) or f"exit {code}"
    return (data.get("result") or {}).get("process_info") or {}, ""


def _herdr1_candidate(pid=None):
    """(ok, why, shell_pid) for the Herdr 1 pane of HERDR_PANE_ID."""
    if os.environ.get("HERDR_ENV") != "1":
        return False, "HERDR_ENV is not 1", None
    pane = os.environ.get("HERDR_PANE_ID")
    if not pane:
        return False, "HERDR_PANE_ID is not set", None
    if not shutil.which("herdr"):
        return False, "no herdr command", None
    info, why = herdr1_processes(pane)
    if why:
        return False, f"pane {pane} is not live ({why})", None
    shell_pid = info.get("shell_pid")
    if not descends_from(shell_pid, pid):
        return False, f"this process does not descend from the shell of pane {pane}", None
    return True, "valid", shell_pid


def detect_backend(pid=None):
    """Select the backend before any terminal action.

    `pid` stands for this process in the proof of the terminal: the agent whose hook started a script that outlives it.

    Return a dict: "backend" is "herdr1", "core" or None (refuse), "line" names each candidate and its result.
    A "core" result also has "terminal" (the address), "space" and "tab" (the labels herdr.space and herdr.tab),
    and "record" (the `herdr-core get` record of the terminal).
    With no HC_TERMINAL_ID the result is "herdr1" with no check: the Herdr 1 path stays as it was.
    """
    terminal = os.environ.get("HC_TERMINAL_ID")
    if not terminal:
        return {"backend": "herdr1", "line": "herdr1: no HC_TERMINAL_ID"}
    # The Herdr 1 lookup first (up to 15 seconds): the record of the core terminal is then the last read of the
    # selection, and a handoff check that uses it sees a retirement during that lookup.
    h1_ok, h1_why, shell_pid = _herdr1_candidate(pid)
    core_ok, core_why, record = _core_candidate(terminal, pid)
    line = f"core (terminal {terminal}): {core_why}; herdr1: {h1_why}"
    if core_ok and h1_ok:
        # Both roots are ancestors of this process, so one contains the other: the nearer (inner) root wins.
        # Equal roots stay unclear.
        core_pid = record.get("pid")
        if shell_pid != core_pid and descends_from(core_pid, pid=shell_pid):
            core_ok = False  # the Herdr 1 pane runs inside the core terminal
        elif shell_pid != core_pid and descends_from(shell_pid, pid=core_pid):
            h1_ok = False  # the core terminal runs inside the Herdr 1 pane
    if core_ok == h1_ok:
        return {"backend": None, "line": line}
    if h1_ok:
        return {"backend": "herdr1", "line": line}
    labels = record.get("labels") or {}
    return {"backend": "core", "line": line, "terminal": record.get("address") or terminal,
            "space": labels.get("herdr.space"), "tab": labels.get("herdr.tab"), "record": record}


def require_backend(script, core=False):
    """Continue on the Herdr 1 backend, and on herdr-core when `core` is True (a ported script).

    Return the result of detect_backend(). Otherwise print one line and exit with the code of contract.json.
    `script` is the key of the script in contract.json backend.refusal_exit, for example "ask".
    """
    found = detect_backend()
    if found["backend"] == "herdr1" or (core and found["backend"] == "core"):
        return found
    code = CONTRACT["backend"]["refusal_exit"][script]
    if found["backend"] == "core":
        print(f"error: the herdr-core backend is detected ({found['line']}); this script is not ported to it yet. "
              "Nothing was done.", file=sys.stderr)
    else:
        print(f"error: cannot select the backend, so nothing was done. {found['line']}", file=sys.stderr)
    sys.exit(code)


def require_herdr_env():
    if os.environ.get("HERDR_ENV") != "1":
        sys.exit("error: not inside a Herdr pane (HERDR_ENV is not 1). Stop; do not control Herdr from outside.")


def herdr_app_pane(found=None):
    """The herdr-core record of the caller's terminal when it is a pane of the Herdr app, else None.

    `found` is the result of detect_backend() (it runs when `found` is None). The record comes only from a
    "core" result: a live terminal that is an ancestor of the caller. A pane of the Herdr app has the labels
    `herdr.space` and `herdr.tab`; a core terminal without them is no pane of the app. A terminal of another
    machine (an address with `/`) is never the caller's pane: the scripts act on nothing then.
    """
    found = detect_backend() if found is None else found
    if found.get("backend") != "core" or not found.get("space") or not found.get("tab"):
        return None
    if not core_local(found.get("terminal")) or not core_local((found.get("record") or {}).get("address") or found["terminal"]):
        return None
    return found["record"]


# ---------------------------------------------------------------------------
# Spaces, tabs and records on herdr-core. See LAYOUT.md, section "On herdr-core".
# ---------------------------------------------------------------------------
def core_local(address):
    """True for an address of this machine: `hc ls` also lists the terminals of other machines as `machine/t1`."""
    return isinstance(address, str) and bool(address) and "/" not in address


def core_role_tab(labels, role):
    """The herdr.tab ID for an agent of `role` in the space of the terminal with `labels`.

    A coordinator goes into the tab of the caller. Each other role has one tab for each space: its ID comes
    from the space and the role, so each agent of a role gets the same tab. The Herdr app makes a new tab
    for an ID that it does not know.
    """
    if role == "coordinator":
        return labels["herdr.tab"]
    return "tb" + hashlib.md5(f"{labels['herdr.space']}:{role}".encode()).hexdigest()


def core_project(terminal):
    """The project name of a terminal: the place that the Herdr app shows for it, else its folder."""
    where = ((terminal.get("labels") or {}).get("where") or "").split(" / ")[0].strip()
    return where or os.path.basename(terminal.get("cwd") or "") or "ws"


def core_record(terminal, opener=None):
    """The record of the skill for a herdr-core terminal, or None when there is no valid one.

    A wiped or copied core state gives old addresses to new terminals, so a record counts only when spawn.py or
    init.py wrote it on herdr-core for this terminal: `backend` is herdr-core, and the `created_ms` of the record is
    the creation time of the terminal. A record without `created_ms` (written before it was stored) counts when its
    `created_at_epoch` is not earlier than the start of the terminal, with CLOCK_SLACK seconds of slack.
    Another record is ignored.
    """
    address = terminal.get("address")
    if not core_local(address):
        return None
    record = read_record(address, opener)
    if not isinstance(record, dict) or record.get("backend") != "herdr-core":
        return None
    return record if _same_core_generation(terminal, record) else None


def _same_core_generation(terminal, record):
    """Return False for a different generation and None if the times cannot be compared."""
    started = terminal.get("created_ms")
    created = record.get("created_ms")
    if created is None:
        created = record.get("created_at_epoch")
    if not isinstance(created, (int, float)) or not isinstance(started, (int, float)):
        return None
    if record.get("created_ms") is not None:
        return created == started
    return created >= started / 1000 - CLOCK_SLACK


def is_retired(terminal):
    """True when the terminal carries the retired-coordinator label."""
    return isinstance(terminal, dict) and (terminal.get("labels") or {}).get("skill.role") == RETIRED_ROLE


def core_role(terminal):
    """The role of a herdr-core terminal: its valid record, else its label skill.role, else None."""
    if is_retired(terminal):
        return None
    role = (core_record(terminal) or {}).get("role") or (terminal.get("labels") or {}).get("skill.role")
    return role if role in ROLES else None


# The link from a task pane to its coordinator, for display only (LAYOUT.md, "On herdr-core"). It gives no
# permission. The value is the bare address of a coordinator terminal of this machine.
COORDINATOR_LABEL = "skill.coordinator"
COORDINATOR_VALUE = re.compile(r"t[1-9][0-9a-z]{0,13}")
TASK_ROLES = ("researcher", "scout", "worker", "reviewer")
LINK_MOVE_SECONDS = 10


def coordinator_link(value):
    """`value` when it is a valid value of the label skill.coordinator, else None."""
    return value if isinstance(value, str) and COORDINATOR_VALUE.fullmatch(value) else None


def warn(message):
    """Print `message` as one line on stderr. It never raises: a closed or broken stderr loses the line only.

    After a failed write the file descriptor of stderr points at /dev/null, so the flush at exit cannot fail
    again and change the exit code (Python exits 120 when it cannot flush a standard stream). With no stderr
    (Python started with file descriptor 2 closed) it prints nothing: print() would write to stdout.
    """
    if sys.stderr is None:
        return
    try:
        print(message, file=sys.stderr, flush=True)
    except Exception:  # for example BrokenPipeError, or ValueError for a closed file
        try:
            target = sys.stderr.fileno()
            devnull = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(devnull, target)
            finally:
                if devnull != target:  # os.open can return the closed descriptor itself: it stays open
                    os.close(devnull)
        except Exception:  # no file descriptor (a closed or in-memory stream): nothing more to do
            pass


def move_coordinator_links(old, new, deadline=None):
    """Point the task panes of the coordinators `old` (addresses) at the coordinator `new`. Best effort.

    A live terminal of this machine (all spaces) moves when its skill.coordinator is in `old`, or when it has
    no skill.coordinator, its `parent` is in `old` and its label skill.role is a task role. Each one gets
    `hc label <address> skill.coordinator=<new>`. The run ends at the earlier of LINK_MOVE_SECONDS from now and
    `deadline` (a time.monotonic() value, optional); with no time left it reads nothing. Each problem goes into
    one warning line (warn) and changes nothing else: no exception, no exit. Return True when each link that
    the scan found moved, else False.
    """
    end = time.monotonic() + LINK_MOVE_SECONDS
    if deadline is not None:
        end = min(end, deadline)
    new = coordinator_link(new)
    old = sorted({a for a in old if coordinator_link(a) and a != new})
    if not new or not old:
        return True
    unread, failed = [], []
    try:
        stopped = _move_coordinator_links(set(old), new, end, unread, failed)
    except Exception as exc:  # the move never changes the outcome of its caller
        stopped = f"the move stopped ({type(exc).__name__})"
    if not (stopped or unread or failed):
        return True
    notes = [stopped] if stopped else []
    if failed:
        notes.append(f"the write failed for {', '.join(failed)}")
    if unread:
        notes.append(f"not read: {', '.join(unread)}")
    warn(f"warning: the coordinator links of {', '.join(old)} were not all moved to {new}: {'; '.join(notes)}. "
         "The phone inbox can show these panes in the wrong group.")
    return False


def _move_coordinator_links(old, new, deadline, unread, failed):
    """The scan of move_coordinator_links. Add to `unread` and `failed`; return why it stopped before the list."""
    def left():
        return max(0.0, deadline - time.monotonic())

    def call(*args):
        # One hc call with the time left. A call that raises counts as failed for its address; the scan goes on.
        try:
            return hc(*args, timeout=left())
        except Exception as exc:
            return None, None, type(exc).__name__

    if not left():
        return "no time left"
    code, data, _ = call("ls", "--json")
    if code != 0 or not isinstance(data, dict) or not isinstance(data.get("terminals"), list):
        return "no terminal list"
    listed = {}
    for entry in data["terminals"]:
        if isinstance(entry, dict) and core_local(entry.get("address")):
            listed.setdefault(entry["address"], entry)
    # A terminal that the list shows as not live holds no live link: no `hc get` for it.
    addresses = [a for a, entry in listed.items() if a != new and a not in old
                 and not (isinstance(entry.get("state"), str) and entry["state"] != "live")]
    for i, address in enumerate(addresses):
        if not left():
            unread += addresses[i:]  # not read before the time limit: each one can hold a link of `old`
            break
        code, t, _ = call("get", address, "--json")
        if code == 3 and core_error_kind(t) == "not_found":
            continue
        if code != 0 or not isinstance(t, dict) or core_error_kind(t):
            unread.append(address)
            continue
        if t.get("state") != "live":
            continue
        labels = t.get("labels") if isinstance(t.get("labels"), dict) else {}
        link, parent = labels.get(COORDINATOR_LABEL), t.get("parent")
        if COORDINATOR_LABEL in labels:
            moves = isinstance(link, str) and link in old
        else:
            moves = isinstance(parent, str) and parent in old and labels.get("skill.role") in TASK_ROLES
        if not moves:
            continue
        code, _, _ = call("label", address, f"{COORDINATOR_LABEL}={new}") if left() else (124, None, "")
        if code != 0:
            failed.append(address)
    return None


# The agent name that herdr-core reports in status.app, for each harness name of the skill that differs.
CORE_APP_HARNESS = {"claude-code": "claude", "antigravity": "agy"}


def core_harness(terminal):
    """The harness of a herdr-core terminal: its status.app (CORE_APP_HARNESS), else its valid record, else None."""
    app = (terminal.get("status") or {}).get("app")
    if app:
        return CORE_APP_HARNESS.get(app, app)
    return (core_record(terminal) or {}).get("harness")


def core_coordinator_record(terminal, space, harness=None):
    """The record that makes the herdr-core terminal `terminal` the coordinator of `space`.

    init.py writes it when a terminal claims a space, role_set.py --coordinator when the owner sets a tab.
    `harness` is the harness that the caller found; without it the record takes core_harness(terminal).
    """
    return {"pane_id": terminal.get("address"), "role": "coordinator",
            "harness": harness or core_harness(terminal),
            "workspace_id": space, "session": "primary", "self": True,
            "backend": "herdr-core", "created_at_epoch": time.time(), "created_ms": terminal.get("created_ms")}


def core_terminals(space=None):
    """The `hc get` records of the live local terminals with a herdr.space label (of `space` when given).

    Each record carries the address of `hc ls`. A terminal that ends between the list and its read (`hc get`
    answers not_found) and a terminal that is not live are left out. Return None when `hc ls` fails or when
    `hc get` fails in another way (a timeout, another exit code, no JSON): a list with a hole is wrong.
    """
    args = ["ls", "--json"] + (["--label", f"herdr.space={space}"] if space else [])
    code, data, raw = hc(*args, timeout=20)
    if code != 0 or not isinstance(data, dict):
        return None
    out = []
    for t in data.get("terminals") or []:
        address = t.get("address") if isinstance(t, dict) else None
        if not core_local(address):
            continue
        code, rec, raw = hc("get", address, "--json", timeout=20)
        if code == 3 and isinstance(rec, dict) and isinstance(rec.get("error"), dict) \
                and rec["error"].get("kind") == "not_found":
            continue
        if code != 0 or not isinstance(rec, dict):
            return None
        if rec.get("state") != "live":
            continue
        got = (rec.get("labels") or {}).get("herdr.space")
        if got and (space is None or got == space):
            out.append(dict(rec, address=address))
    return out


def core_error_kind(data):
    """The `error.kind` of an `hc` answer, or None."""
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        return data["error"].get("kind") or "error"
    return None


def core_get(target, timeout=20):
    """(state, terminal) for a name or an address of herdr-core, read with `hc get` within `timeout` seconds.

    state "ok": `terminal` is the record, with its address. "not_found": the core knows no such terminal.
    "remote": the target or its address is a terminal of another machine. "error": another failure;
    `terminal` is then the raw text.
    """
    if not isinstance(target, str) or not target or target.startswith("-") or not core_local(target):
        return "remote" if isinstance(target, str) and "/" in target else "error", target
    code, data, raw = hc("get", target, "--json", timeout=timeout)
    if code == 3 and core_error_kind(data) == "not_found":
        return "not_found", None
    if code != 0 or not isinstance(data, dict) or core_error_kind(data):
        return "error", raw
    data = dict(data, address=data.get("address") or target)
    if not core_local(data["address"]):
        return "remote", data
    return "ok", data


def ask_reply(output):
    """Only a fresh assistant reply, never screen text or a reply recovered after an API error."""
    head, separator, body = output.partition("--- reply ---\n")
    notes = CONTRACT["ask"]
    if not separator or any(marker in head for marker in ("--- screen tail ---", notes["no_new_reply_line"],
                                                          notes["no_transcript_line"], notes["api_error_note"])):
        return ""
    return body.strip()


def core_info(terminal):
    """The agent info of a herdr-core terminal in the shape of `herdr agent get`, so the shared code can use it.

    pane_id is the address and agent is the harness (core_harness). In a kit edition with Claude Code, a Claude Code terminal also gets
    `agent_session` from the sessions file of its process (claude_core_session), so session_file() finds its
    transcript.
    """
    status = terminal.get("status") or {}
    foreground = terminal.get("foreground") or {}
    info = {"pane_id": terminal.get("address"), "name": terminal.get("name"), "agent": core_harness(terminal),
            "agent_status": status.get("state"), "cwd": terminal.get("cwd"), "foreground_cwd": foreground.get("cwd"),
            "pid": foreground.get("pid") or terminal.get("pid"), "turn": terminal.get("turn")}
    # The harness is read once: a kit edition without Claude Code reads no sessions file of a Claude Code process.
    if info["agent"] == "claude" and "claude" in EDITION_HARNESSES:
        sid = claude_core_session(info["pid"])
        if sid:
            info["agent_session"] = {"kind": "id", "value": sid}
    return info


def claude_core_session(pid):
    """The sessionId that Claude Code wrote in ~/.claude/sessions/<pid>.json for its process, or None.

    After /clear or a resume, the file names the new session of the same process.
    """
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    return claude_session_id(os.path.expanduser(f"~/.claude/sessions/{pid}.json"))


def claude_session_id(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    sid = data.get("sessionId") if isinstance(data, dict) else None
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9-]+", sid):
        return None
    return sid


def core_screen(address, lines=60, *, strict=False):
    """The screen and the last `lines` lines of history of a herdr-core terminal, as text (`hc read`).

    The text comes from the JSON answer. The plain output of `hc read` can end with a line of hc itself (`[hc] only its
    screen: ...`, `[hc] incomplete: ...`), and a check of the end of the screen then sees that line and not the pane.
    """
    return _core_screen(address, lines, strict)[0]


def core_screen_shown(address, lines=60):
    """core_screen for a reader: a last line of its own says when the screen is incomplete, with the reason of the core.

    Not for a check of the end of a screen: that takes core_screen."""
    text, why = _core_screen(address, lines, False)
    return f"{text}\n[incomplete screen: {why}]" if why else text


def _core_screen(address, lines, strict):
    """(text, why it is incomplete or None) of core_screen."""
    code, data, raw = hc("read", address, "--lines", str(lines), "--json", timeout=20)
    text = data.get("text") if code == 0 and isinstance(data, dict) else None
    if isinstance(text, str):
        why = data.get("why") or (data.get("complete") is False and "older output may be missing")
        return text.strip(), why or None
    if strict:
        raise OSError(f"screen read failed for {address}")
    return f"(hc read {address} failed: {raw[:300]})", None


INPUT_RULE_MIN = 10  # `─` characters of a rule of an input box

# The last line of an open panel of Claude Code, for example `enter to confirm · esc to cancel`. The panel takes the keys
# while the box below it looks empty, and herdr-core reports `done`. The same pattern is in packages/commandr/orders.mjs
# and in the owner popup.
PANEL_KEYS = re.compile(r"· esc to (?!interrupt\b)[a-z ]+$", re.IGNORECASE)


def is_input_rule(line):
    """True for a rule of an input box: a line that starts and ends with `─` (a Pi rule can hold `↑ 3 more`)."""
    s = line.strip()
    return s[:1] == "─" and s[-1:] == "─" and s.count("─") >= INPUT_RULE_MIN


def panel_in(screen):
    """True when `screen` of a Claude Code terminal shows an open panel: PANEL_KEYS directly above the input box, below
    it, or at the end of a screen with no box. Only for Claude Code: a reply of another program can end like that."""
    lines = [line.rstrip() for line in screen.split("\n")]
    rules = [i for i, line in enumerate(lines) if is_input_rule(line)]
    top, bottom = rules[-2:] if len(rules) > 1 else (len(lines), len(lines))
    above = next((line for line in reversed(lines[:top]) if line), "")
    return any(PANEL_KEYS.search(line) for line in (above, *lines[bottom + 1:]))


def panel_open(address, *, timeout=10):
    """The check directly before a send to a Claude Code terminal of herdr-core: True when its screen
    shows an open panel (panel_in).

    The Enter of a send would choose an answer of that panel. False also when the screen cannot be read. The read takes
    no history, so herdr-core does not scroll the terminal."""
    code, data, _ = hc("read", address, "--json", timeout=timeout)
    text = data.get("text") if code == 0 and isinstance(data, dict) else None
    return isinstance(text, str) and panel_in(text)


def error_code(data):
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        return data["error"].get("code") or "error"
    return None


def agent_info(target, timeout=HERDR_TIMEOUT):
    """Return the agent record for a pane id or agent name, or None."""
    code, data, raw = herdr("agent", "get", target, timeout=timeout)
    if code != 0 or error_code(data) or not data:
        return None
    return data.get("result", {}).get("agent")


# The names of a harness program in Herdr 1: the names that Herdr 0.9.5 itself takes for the agent (its lookup_agent).
HERDR1_PROGRAMS = {"claude": ("claude", "claude-code"), "agy": ("agy", "antigravity", "antigravity-cli")}
SCRIPT_RUNTIMES = ("node", "bun")
# The options of node and bun before the script that take the next word as their value.
RUNTIME_VALUE_OPTIONS = ("-r", "--require", "--import", "--loader", "--experimental-loader", "--inspect-port")
PI_CLI = re.compile(r"/node_modules/@earendil-works/pi-coding-agent/dist/(?:bundle/)?cli\.js$")


def program_name(path):
    return re.sub(r"\.(?:[cm]?js|exe)$", "", os.path.basename(path).lstrip("-").lower())


def runtime_script(argv):
    """The script that the node or bun command line `argv` runs, or "" (none, or code on the command line)."""
    words = iter(argv[1:])
    for word in words:
        if word == "--":
            return next(words, "")
        if not word.startswith("-"):
            return word
        if re.match(r"-[ep]|--(?:eval|print)(?:=|$)", word):
            return ""
        if word in RUNTIME_VALUE_OPTIONS:
            next(words, None)
    return ""


def harness_program(process, harness):
    """"native" when the Herdr 1 process `process` is a program of `harness`, "script" when node or bun runs it, else "".

    The command line decides. The process name alone is no proof: Linux names a script after its file, so a launcher
    script `pi` that starts Pi as its child also has the name `pi`, with the script as argument of its shell."""
    argv, names = process.get("argv") or [], HERDR1_PROGRAMS.get(harness, (harness,))
    program = program_name(argv[0]) if argv else ""
    if program in SCRIPT_RUNTIMES:
        script = runtime_script(argv)
        return "script" if program_name(script) in names or harness == "pi" and PI_CLI.search(script) else ""
    if program in names:
        return "native"
    named = program and process.get("name") in names and not any(program_name(word) in names for word in argv[1:3])
    return "native" if named else ""


def with_agent_pid(info, running=True):
    """The Herdr 1 agent record `info` with `pid` and `start` (process_start) of its harness process, or None for both.

    `herdr agent get` (0.9.5) gives no process. The harness is the one program of its kind (harness_program) in the
    foreground process group of the pane, also below a launcher that stays. A program of the same name below a native
    harness belongs to that harness, for example its MCP server. None when no process or more than one is left, and when
    the process is stopped or gone: a caller must refuse then. `running` False: a stopped process counts too."""
    processes, _ = herdr1_processes(info["pane_id"])
    harness = CORE_APP_HARNESS.get(info.get("agent"), info.get("agent"))
    found = {process["pid"]: kind for process in processes.get("foreground_processes") or []
             if (kind := harness and harness_program(process, harness))}
    if len(found) > 1:
        native = [pid for pid, kind in found.items() if kind == "native"]
        found = [pid for pid in found if not any(root != pid and descends_from(root, pid) for root in native)]
    pid = next(iter(found)) if len(found) == 1 else None
    start = process_start(pid, running=running) if pid else None
    return dict(info, pid=pid if start else None, start=start)


def session_file(info):
    """Resolve the transcript file of a Pi or Claude Code agent. Return path or None."""
    sess = (info or {}).get("agent_session") or {}
    value = sess.get("value")
    if not value:
        return None
    if sess.get("kind") == "path":
        return value if os.path.isfile(value) else None
    hits = glob.glob(os.path.expanduser(f"~/.claude/projects/*/{value}.jsonl"))
    return hits[0] if hits else None


# ---------------------------------------------------------------------------
# Pi session files on disk, for a Pi pane that Herdr gives no transcript path
# (a pane without HERDR_SOCKET_PATH reports no session).
# ---------------------------------------------------------------------------
# pi-bolt: the agent name of the retired Pi-Bolt runtime; old pane records still carry it.
PI_AGENTS = ("pi", "pi-bolt")
# The harnesses that this kit edition starts: pi, claude with harness_claude.py, agy with harness_agy.py. The core
# edition leaves out both files (scripts/editions/core.txt), so spawn.py, delegate.py, handoff.py and role_set.py start
# pi panes only there. The Pi extensions of tenantext read the same files (src/edition.ts).
EDITION_HARNESSES = tuple(harness for harness, marker in (("pi", None), ("claude", "harness_claude.py"),
                                                           ("agy", "harness_agy.py"))
                          if marker is None or os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                           marker)))
# The options of spawn.py, delegate.py and handoff.py that only the harness claude takes.
CLAUDE_OPTIONS = ("[--unattended]",)
# --account of an edition without the harness claude: the account of a row of the model table.
TABLE_ACCOUNT = ("--account applies only to a name of the model table in this kit edition: it selects that account of "
                 "the row.")


def edition_doc(doc, harnesses=EDITION_HARNESSES):
    """The usage text `doc` of a herdr script for this kit edition. The full edition gets it unchanged. Another
    edition gets the summary and the Usage block only: the harness lists name the harnesses of the edition, and the
    options of the harness claude go when the edition lacks it. --account stays, with the note TABLE_ACCOUNT. The rest
    of the text describes each harness, and the skill texts of the edition (SKILL.md, SPAWN.md) give it."""
    if doc is None or {"pi", "claude", "agy"} <= set(harnesses):  # python -OO removes each docstring
        return doc
    lines = doc.splitlines()
    end = next(index for index, line in enumerate(lines) if line.startswith("Usage:"))
    while end + 1 < len(lines) and lines[end + 1].strip():
        end += 1
    text = "\n".join(lines[:end + 1])
    for listed in ("pi|claude|agy", "claude|pi|agy"):
        text = text.replace(listed, "|".join(harnesses))
    if "claude" not in harnesses:
        for option in CLAUDE_OPTIONS:
            text = text.replace(f" {option}", "")
        if "--account" in text:
            text += "\n\n" + TABLE_ACCOUNT
    return text + "\n\nSKILL.md and SPAWN.md of the herdr skill describe the inputs, contract.json the exit codes.\n"


# The prompt text that must be in the user entry. Pi can keep stray editor characters before it.
# A prompt up to this length must end the user entry; a longer one must be in it.
PROMPT_MATCH_CHARS = 200
# A shorter prompt (such as "continue") is too common to identify a session.
PROMPT_MIN_CHARS = 20
# Slack for the clock of the file system and the timestamp of the entry.
CLOCK_SLACK = 2


def pi_session_dir_name(cwd):
    """The folder name that Pi gives the sessions of a working directory.

    The same rule as getDefaultSessionDirPath of Pi: drop one leading separator, then each / \\ : becomes -.
    """
    return "--" + re.sub(r"[/\\:]", "-", re.sub(r"^[/\\]", "", cwd)) + "--"


def pi_agent_dirs():
    """The agent directories where a Pi pane can write: the caller's, the default and the kit profiles."""
    home = pathlib.Path.home()
    dirs = [os.environ.get("PI_CODING_AGENT_DIR"), home / ".pi" / "agent"]
    dirs += sorted((home / ".pi" / "profiles").glob("*"))
    out = []
    for d in dirs:
        if not d:
            continue
        d = pathlib.Path(os.path.expanduser(str(d))).resolve()
        if d not in out and d.is_dir():
            out.append(d)
    return out


def _entry_epoch(entry):
    try:
        return datetime.datetime.fromisoformat(str(entry["timestamp"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, TypeError):
        return None


def _user_text(entry):
    msg = entry.get("message")
    if entry.get("type") != "message" or not isinstance(msg, dict) or msg.get("role") != "user":
        return None
    content = msg.get("content")
    if isinstance(content, str):
        return content
    return "".join(p.get("text", "") for p in content or [] if isinstance(p, dict) and p.get("type") == "text")


def _squash(text):
    return " ".join(text.split())


# herdr-core wraps the text that `hc send` types: the user entry is `<hc from="t11">prompt</hc>`.
HC_WRAPPER = re.compile(r'<hc from="[^"]*">(.*)</hc>$', re.DOTALL)


def _prompt_matches(text, needle):
    """True when the squashed user text ends with the needle (a short prompt) or holds it (a long prompt).

    The text inside a trailing herdr-core wrapper counts the same way, so a sent prompt matches its entry.
    """
    texts = [_squash(text)]
    wrapped = HC_WRAPPER.search(texts[0])
    if wrapped:
        texts.append(wrapped.group(1).strip())
    return any(needle in t if len(needle) > PROMPT_MATCH_CHARS else t.endswith(needle) for t in texts)


def _session_match(path, cwds, since, needle):
    """Return the line after the matching user entry, or None.

    The header must name one of `cwds`. A user entry written at or after `since` must end with the needle
    (a short prompt) or hold it (a long prompt).
    """
    found = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f):
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(d, dict):
                    continue
                if n == 0:
                    if d.get("type") != "session" or os.path.realpath(str(d.get("cwd") or "")) not in cwds:
                        return None
                    continue
                text = _user_text(d)
                if text is not None and _prompt_matches(text, needle):
                    when = _entry_epoch(d)
                    if when is not None and when >= since - CLOCK_SLACK:
                        found = n + 1
    except OSError:
        return None
    return found


def pi_launch_file(cwd, sid):
    """Find the session named at launch, independent of the pane's current folder and prompt text."""
    folders = {d / "sessions" / pi_session_dir_name(cwd) for d in pi_agent_dirs()}
    custom = os.environ.get("PI_CODING_AGENT_SESSION_DIR")
    if custom and os.path.isabs(custom):
        folders.add(pathlib.Path(custom))
    # The sessions folder of the default agent directory can be a link into a profile: one folder, one file. A file
    # that is itself a link keeps its own path, and open_transcript refuses it.
    hits = {p for folder in {f.resolve() for f in folders} for p in folder.glob(f"*_{sid}.jsonl")}
    if len(hits) > 1:
        raise ValueError("ambiguous Pi launch")
    return str(hits.pop()) if hits else None


def find_pi_session(cwds, since, prompt, agent_dirs=None):
    """Return (path, start line) of the one Pi session file of a pane, or None when it is not certain.

    A candidate is a *.jsonl file in <agent dir>/sessions/<folder of the cwd>, modified at or after `since`
    (epoch seconds), whose header names the cwd. With a prompt, the file must also hold a user entry
    written at or after `since` that ends with the prompt (up to PROMPT_MATCH_CHARS characters) or holds
    the whole prompt (a longer prompt); the start line is the line after it.
    A prompt shorter than PROMPT_MIN_CHARS, no file or more than one file gives None.
    """
    real = {os.path.realpath(c) for c in cwds if c}
    if not real:
        return None
    needle = _squash(prompt)
    if len(needle) < PROMPT_MIN_CHARS:
        return None
    names = {pi_session_dir_name(c) for c in set(cwds) | real if c}
    seen, hits = set(), []
    for agent_dir in pi_agent_dirs() if agent_dirs is None else agent_dirs:
        for name in names:
            for path in pathlib.Path(agent_dir, "sessions", name).glob("*.jsonl"):
                try:
                    key = path.resolve()
                    if key in seen or path.stat().st_mtime < since - CLOCK_SLACK:
                        continue
                except OSError:
                    continue
                seen.add(key)
                line = _session_match(path, real, since, needle)
                if line is not None:
                    hits.append((str(path), line))
    return hits[0] if len(hits) == 1 else None


DISK_NOTE = "note: Herdr gave no transcript path; the reply below is from the Pi session file on disk: "


# ---------------------------------------------------------------------------
# The transcript of an agy (Antigravity CLI) pane. The core gives no path and agy writes no cwd, so ask.py
# takes a file only when exactly one transcript holds the sent prompt after the send. Under ~/.gemini/
# the skill opens only transcripts (including the full one for a cut handoff input), never login or settings files.
# The schema is not documented; these fields come from real files of agy 1.5.15.
# ---------------------------------------------------------------------------
AGY_TRANSCRIPT = os.path.join(".system_generated", "logs", "transcript.jsonl")
# agy wraps the typed text: <USER_REQUEST>text</USER_REQUEST>, then metadata blocks.
AGY_REQUEST = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.DOTALL)
AGY_NOTE = "note: the reply below is from the agy transcript on disk: "
AGY_CUT = "\n[... the agy transcript cut this reply; read the result file of the task; with no result file, read the rest on the screen of the pane ...]"


def agy_brain_dir():
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain")


def _agy_rows(path, start_line=0):
    """The JSON objects of an agy transcript after start_line, with their 0-based line numbers. A read error goes to
    the caller: find_agy_transcript and agy_texts then give None, and ask.py reads again."""
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f):
            if n < start_line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(d, dict):
                yield n, d


def _agy_epoch(d):
    try:
        return datetime.datetime.fromisoformat(str(d["created_at"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, TypeError):
        return None


def find_agy_transcript(since, prompt, brain=None):
    """Return (path, start line) of the one agy transcript that holds the prompt, or None when it is not certain.

    A candidate is <brain>/<conversation id>/.system_generated/logs/transcript.jsonl, modified at or after
    `since`, with a USER_INPUT entry created at or after `since` whose request text matches the prompt by the
    rule of the Pi search (_prompt_matches). The start line is the line after that entry. A prompt shorter
    than PROMPT_MIN_CHARS, no file or more than one file gives None.
    """
    try:
        return _find_agy_transcript(since, prompt, brain)
    except Exception:  # noqa: BLE001 - an unknown transcript shape gives no path, never a traceback after the send
        return None


def _find_agy_transcript(since, prompt, brain):
    needle = _squash(prompt or "")
    if len(needle) < PROMPT_MIN_CHARS:
        return None
    hits = []
    for path in glob.glob(os.path.join(brain or agy_brain_dir(), "*", AGY_TRANSCRIPT)):
        try:
            if os.stat(path).st_mtime < since - CLOCK_SLACK:
                continue
        except OSError:
            continue
        found = None
        for n, d in _agy_rows(path):
            content = d.get("content")
            if d.get("type") != "USER_INPUT" or not isinstance(content, str):
                continue
            request = AGY_REQUEST.search(content)
            when = _agy_epoch(d)
            if (_prompt_matches(request.group(1) if request else content, needle)
                    and when is not None and when >= since - CLOCK_SLACK):
                found = n + 1
        if found is not None:
            hits.append((path, found))
    return hits[0] if len(hits) == 1 else None


def _agy_final(d):
    """True for a PLANNER_RESPONSE that ends a turn: done, with text, and no tool call."""
    content = d.get("content")
    return (d.get("type") == "PLANNER_RESPONSE" and d.get("status") == "DONE" and not d.get("tool_calls")
            and isinstance(content, str) and bool(content.strip()))


def agy_texts(path, start_line=0):
    """The final replies of an agy transcript after start_line; [] while the last PLANNER_RESPONSE is no final one.

    start_line is the line after the USER_INPUT of the prompt: the reading stops at the next USER_INPUT, so a
    later turn in the same conversation gives no reply. A reply that agy cut in the file (its field
    truncated_fields is a list that names content) ends with the AGY_CUT line. A row of another shape counts
    as no row. The reader never raises: a failure gives None, and the caller then shows the screen.
    """
    out, last = [], None
    try:
        for _, d in _agy_rows(path, start_line):
            if d.get("type") == "USER_INPUT":
                break
            if d.get("type") != "PLANNER_RESPONSE":
                continue
            last = d
            if _agy_final(d):
                fields = d.get("truncated_fields")
                cut = isinstance(fields, list) and "content" in fields
                out.append(d["content"].strip() + (AGY_CUT if cut else ""))
    except Exception:  # noqa: BLE001 - an unknown transcript shape must never lose the reply after the send
        return None
    return out if last is not None and _agy_final(last) else []


def _pane_cwds(info):
    return [c for c in (info.get("cwd"), info.get("foreground_cwd")) if c]


def _header(path):
    """The header of a Pi session file, or None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            d = json.loads(f.readline())
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("type") == "session" else None


def _header_cwd(path):
    """The realpath of the cwd in the header of a Pi session file, or None."""
    d = _header(path)
    return os.path.realpath(str(d["cwd"])) if d and d.get("cwd") else None


def _newer_session(path, started):
    """True when another session file of the same folder, in any agent directory, has a later header time.

    After /new, /resume or a restart of the agent in the pane, that file is the current session of the pane.
    A file of another pane in the same cwd that started later also counts: the caller then refuses.
    """
    folder = pathlib.Path(path).parent
    me = pathlib.Path(path).resolve()
    for d in {folder} | {pathlib.Path(a, "sessions", folder.name) for a in pi_agent_dirs()}:
        for other in d.glob("*.jsonl"):
            try:
                if other.resolve() == me:
                    continue
            except OSError:
                continue
            when = _entry_epoch(_header(other) or {})
            if when is not None and when > started:
                return True
    return False


def save_pi_session(info, path):
    """Keep the session file that a prompt matched in the pane record, for later runs without a prompt.

    Only a record that spawn.py (or the first use of the skill) wrote for this pane gets it: the skill makes
    no record for a pane that it did not start. spawn.py writes a whole new record, so a reused pane id loses it.
    """
    pane_id = (info or {}).get("pane_id")
    record = read_record(pane_id) if pane_id else None
    if not record or record.get("pane_id") != pane_id:
        return
    cwd = _header_cwd(path)
    if cwd is None:
        return
    record["pi_session"] = {"pane_id": pane_id, "path": os.path.realpath(path), "cwd": cwd,
                            "saved_at_epoch": time.time()}
    if read_record(pane_id) is None:
        return  # close.py removed the record meanwhile: do not bring it back
    write_record(pane_id, record)


def saved_pi_session(info):
    """The session file that an earlier prompt in this pane matched, or None when it is not certain.

    The record and the saved entry name this pane id, the agent name and the harness of the record and the
    pane are the same and Pi, the file exists, and its header cwd is the current cwd of the pane.
    The header time of the file is not earlier than the record (a pane id that a hand-started pane reuses),
    and no other file of the same session folder has a later header time (_newer_session).
    """
    info = info or {}
    pane_id = info.get("pane_id")
    if not pane_id or info.get("agent") not in PI_AGENTS:
        return None
    record = read_record(pane_id) or {}
    saved = record.get("pi_session")
    if (not isinstance(saved, dict) or record.get("pane_id") != pane_id or saved.get("pane_id") != pane_id
            or record.get("harness") not in PI_AGENTS or record.get("name") != info.get("name")):
        return None
    path = saved.get("path")
    if not isinstance(path, str) or not os.path.isfile(path):
        return None
    cwd = _header_cwd(path)
    if cwd is None or cwd != saved.get("cwd") or cwd not in {os.path.realpath(c) for c in _pane_cwds(info)}:
        return None
    started, created = _entry_epoch(_header(path) or {}), record.get("created_at_epoch")
    if (started is None or not isinstance(created, (int, float)) or started < created - CLOCK_SLACK
            or _newer_session(path, started)):
        return None
    return path


def pi_disk_session(info, prompt=None, since=None):
    """The session file on disk of a Pi pane that Herdr gives no transcript path: (path, start line) or None.

    The file must hold the prompt in a user entry written at or after `since` (the send time).
    Without a prompt (a wait-only run, last-reply.py) only the file that an earlier prompt in this pane
    matched counts (saved_pi_session), from line 0: a search would be uncertain, because another Pi session
    in the same cwd can be the only file.
    """
    if (info or {}).get("agent") not in PI_AGENTS:
        return None
    if prompt is None:
        path = saved_pi_session(info)
        return (path, 0) if path else None
    return find_pi_session(_pane_cwds(info), since, prompt)


def transcript_rows(path):
    """One read of a transcript: the entry of each line, None for a line that is no JSON object. The line numbers of the
    readers are the indexes. A decision about a text and the text itself come from the same read.
    None after a read error: a part of the file never counts as the whole one. A file that does not exist has no rows."""
    rows = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    d = None
                rows.append(d if isinstance(d, dict) else None)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    return rows


def pi_turn_done(rows, start_line=0):
    """True when the turn after start_line in the rows of a Pi session file ended with a final reply.

    The last message, compaction or custom_message entry must be a final reply: an assistant message with
    text that calls no tool and did not fail (stopReason is not toolUse, error or aborted). Pi retries after a
    failed attempt. A custom_message can start a new turn. Pi writes other entries (such as state-only custom
    ones) after the reply; they do not count. The reply is then the last one of reply_texts.
    """
    last = next((d for d in reversed(rows[start_line:])
                 if d and d.get("type") in ("message", "compaction", "custom_message")), {})
    msg = last.get("message") if last.get("type") == "message" else None
    if (not isinstance(msg, dict) or msg.get("role") != "assistant"
            or msg.get("stopReason") in ("toolUse", "error", "aborted")):
        return False
    content = msg.get("content")
    if isinstance(content, list) and any(isinstance(p, dict) and p.get("type") == "toolCall" for p in content):
        return False
    return bool(_message_text(content))


def _message_text(content):
    """The text of the content of a message, stripped."""
    if isinstance(content, str):
        return content.strip()
    return "\n".join(p.get("text", "") for p in content or []
                     if isinstance(p, dict) and p.get("type") == "text").strip()


def reply_texts(rows, start_line=0):
    """[(line, text)] of the assistant messages with text from start_line on (0-based)."""
    out = []
    for n, d in enumerate(rows[start_line:], start_line):
        msg = d.get("message") if d and not d.get("isSidechain") else None
        text = _message_text(msg.get("content")) if isinstance(msg, dict) and msg.get("role") == "assistant" else ""
        if text:
            out.append((n, text))
    return out


def assistant_texts(path):
    """The assistant text messages of a transcript, or None after a read error."""
    rows = transcript_rows(path)
    return None if rows is None else [text for _, text in reply_texts(rows)]


def line_count(path):
    """The lines of a transcript: 0 when the file does not exist, None after a read error."""
    try:
        with open(path, "rb") as f:
            return sum(1 for _ in f)
    except FileNotFoundError:
        return 0
    except OSError:
        return None


def screen_tail(target, lines=60, timeout=HERDR_TIMEOUT):
    code, data, raw = herdr("agent", "read", target, "--source", "recent-unwrapped", "--lines", str(lines),
                            timeout=timeout)
    if data and not error_code(data):
        r = data.get("result", {})
        text = (r.get("read") or r).get("text")
        if text:
            return text
    return raw


def clip(text, max_chars, head=0):
    if len(text) <= max_chars:
        return text
    if head == 0:
        return f"[... first {len(text) - max_chars} characters omitted ...]\n" + text[len(text) - max_chars:]
    tail = max_chars - head
    return text[:head] + f"\n[... {len(text) - max_chars} characters omitted ...]\n" + text[len(text) - tail:]


# ---------------------------------------------------------------------------
# The contract of the scripts (contract.json) and the roles (roles.json).
# ---------------------------------------------------------------------------
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def skill_json(name):
    """A JSON file of this skill, for example contract.json or roles.json."""
    with open(os.path.join(SKILL_DIR, name), encoding="utf-8") as f:
        return json.load(f)


CONTRACT = skill_json("contract.json")
RETIRED_ROLE = CONTRACT["handoff"]["retired_role"]


def exit_codes(script):
    """The exit codes of `ask` or `spawn` by name, from contract.json."""
    return {name: entry["code"] for name, entry in CONTRACT[script]["exit"].items()}


# ---------------------------------------------------------------------------
# Layout and names. See LAYOUT.md.
# ---------------------------------------------------------------------------
ROLES = list(skill_json("roles.json")["roles"])
STATE_DIR = os.environ.get("HERDR_SKILL_STATE_DIR") or os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "herdr-skill")
NAME_MAX = 32


def api(method, params):
    """Call a socket API method that the CLI does not expose (for example tab.move)."""
    path = os.environ.get("HERDR_SOCKET_PATH")
    if not path:
        return None
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(path)
        s.sendall((json.dumps({"id": "skill:" + method, "method": method, "params": params}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        return json.loads(buf.decode().splitlines()[0])
    except (OSError, ValueError, IndexError):
        return None


def record_path(pane_id):
    return os.path.join(STATE_DIR, "panes", pane_id.replace(":", "_").replace("/", "_") + ".json")


def read_record(pane_id, opener=None):
    try:
        with open(record_path(pane_id), opener=opener) as f:
            return json.load(f)
    except (OSError, ValueError):  # ValueError: bad JSON or bytes that are not UTF-8
        return None


def write_record(pane_id, data):
    """Write the whole record through a temporary file, so a reader never sees half a record."""
    path = record_path(pane_id)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def remove_record(pane_id):
    try:
        os.remove(record_path(pane_id))
    except OSError:
        pass


def watch_dir(env=None):
    """The folder of the watch records of the caller's pane, or None outside a pane.

    The key holds both pane variables, `<HC_TERMINAL_ID>+<HERDR_PANE_ID>`, each one empty when unset: the reader of an
    agent has the environment of the agent, and a pane of one backend inside a terminal of the other still gets its own
    key. The panel of the tenantext Claude Code plugin and the agy status line build the same key.
    """
    env = os.environ if env is None else env
    ids = [env.get("HC_TERMINAL_ID") or "", env.get("HERDR_PANE_ID") or ""]
    if not any(ids):
        return None
    return os.path.join(STATE_DIR, "watches", "+".join(re.sub(r"[^A-Za-z0-9_-]", "_", i) for i in ids))


def begin_watch(target, name, timeout, watcher=None):
    """Write the watch record of this process, `<watch_dir>/<pid>.json`, and remove it at exit. Return its path or None.

    The record holds the watcher pane, the target pane, the shown name of the target, the start, the process ID and
    the timeout: no prompt and no reply. A failure to write it never stops the wait. A kill by a signal leaves the
    file; the Claude Code panel or the agy status line drops it because the process is gone, and the next call in
    this pane removes it first.
    """
    folder = watch_dir()
    if not folder:
        return None
    path = os.path.join(folder, f"{os.getpid()}.json")
    tmp = f"{path}.tmp"
    record = {"watcher": watcher or os.environ.get("HC_TERMINAL_ID") or os.environ.get("HERDR_PANE_ID"),
              "target": target, "name": name or target, "started": time.time(), "pid": os.getpid(),
              "timeout": timeout}
    created = False
    try:
        os.makedirs(os.path.dirname(folder), mode=0o700, exist_ok=True)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        for entry in os.listdir(folder):  # the records and temporary files of dead processes of this pane
            match = re.fullmatch(r"([0-9]+)\.json(\.tmp)?", entry)
            try:
                if match:
                    os.kill(int(match.group(1)), 0)
            except ProcessLookupError:
                end_watch(os.path.join(folder, entry))
            except (OSError, OverflowError):
                pass
        # O_EXCL: never write into a file that this call did not create; O_NOFOLLOW: never through a link.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        created = True
        with os.fdopen(fd, "w") as f:
            json.dump(record, f)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        if created:
            end_watch(tmp)
        return None
    atexit.register(end_watch, path)
    return path


def end_watch(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# The task ledger of a space (herdr-core). One private file per space records each task pane that a coordinator
# watches: the identity of the terminal, the owner, the send state, the watcher and the outcome. A watcher process
# (watch.py --task) publishes into it; a coordinator collects from it (watch.py --collect), also after a restart, a new
# session or a coordinator change. The file is the state; no Pi process keeps it.
# ---------------------------------------------------------------------------
TASK_FINAL = ("collected", "stopped")  # an explicit stop stays stopped, a collected task stays collected
LEDGER_LOCK_SECONDS = 10
LEDGER_KEEP_SECONDS = 7 * 86400  # a collected or stopped task leaves the file, with its task folder, after this time
LEDGER_VERSION = 1


# The thinking levels of spawn.py.
THINKING = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
# The values of `agy --effort` (agy --help of agy 1.5.15). A slug of `agy models` can end with one of them.
AGY_EFFORT = ["low", "medium", "high", "xhigh", "max"]


def review_problem(reviews, number, role):
    """Why the options --reviews and --round are refused for a task pane of `role`, or None. contract.json has the
    forms, because the Pi extension checks them too."""
    form = CONTRACT["watch"]["review"]
    if reviews is not None and not re.fullmatch(form["reviews"], reviews):
        return "--reviews needs one commit, range (<a>..<b>), task key or pane address, at most 200 characters and no path"
    if number is not None and not re.fullmatch(form["round"], number):
        return "--round needs a whole number from 1 to 99"
    if (reviews is not None or number is not None) and role != "reviewer":
        return "--reviews and --round are for the role reviewer only"
    return None


class LedgerError(OSError):
    """The ledger cannot be locked, read or written. Nothing was changed."""


def ledger_dir(space):
    """The private folder of the ledger of `space` on this machine."""
    key = re.sub(r"[^A-Za-z0-9_-]", "_", space) if isinstance(space, str) else ""
    if not key:
        raise LedgerError("no space id")
    return os.path.join(STATE_DIR, "spaces", f"core-{key}")


def private_dir(path):
    """Make `path` a folder of this user with mode 0700. Raise LedgerError for a link or a folder of another user."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise LedgerError(f"{path} is not a folder of this user")
    if st.st_mode & 0o077:
        os.chmod(path, 0o700)
    return path


def ledger_locked(space, wait=LEDGER_LOCK_SECONDS):
    """Hold the exclusive lock of the ledger of `space`. Yield its folder. Raise LedgerError after `wait` seconds."""
    return locked_file(ledger_dir(space), "tasks.lock", f"ledger lock of {space}", wait)


@contextlib.contextmanager
def locked_file(folder, filename, label, wait):
    """Hold a private file lock for pane creation or the task ledger. Yield its folder."""
    import fcntl
    try:
        path = os.path.join(private_dir(folder), filename)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise LedgerError(f"cannot open the {label}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise LedgerError(f"the {label} {path} is not a private file of this user")
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LedgerError(f"the {label} stayed locked for {wait} seconds") from None
                time.sleep(0.05)
            except OSError as exc:
                raise LedgerError(f"cannot take the {label}: {exc}") from exc
        yield folder
    finally:
        os.close(fd)  # the close releases the lock


def ledger_path(space):
    return os.path.join(ledger_dir(space), "tasks.json")


def ledger_read(space, *, tolerate_bad_tasks=False, opener=os.open):
    """The ledger of `space`: {"version", "space", "tasks": {key: task}}. Empty when there is no file.

    Raise LedgerError for a file that is not private, not JSON or of another space: no caller writes over it.
    A task that is no object also raises it, except with `tolerate_bad_tasks`: that caller only reads, and names the task.
    """
    path = ledger_path(space)
    try:
        fd = opener(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {"version": LEDGER_VERSION, "space": space, "tasks": {}}
    except OSError as exc:
        raise LedgerError(f"cannot read the ledger {path}: {exc}") from exc
    try:
        with os.fdopen(fd, encoding="utf-8") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise LedgerError(f"the ledger {path} is not private to this user")
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise LedgerError(f"cannot read the ledger {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("space") != space or not isinstance(data.get("tasks"), dict):
        raise LedgerError(f"the ledger {path} has no task list of the space {space}")
    if data.get("version") != LEDGER_VERSION:
        raise LedgerError(f"the ledger {path} has the version {data.get('version')!r}; this script reads version "
                          f"{LEDGER_VERSION} only")
    bad = [key for key, task in data["tasks"].items() if not isinstance(task, dict)]
    if bad and not tolerate_bad_tasks:
        raise LedgerError(f"the ledger {path} has a task row that is not an object: {bad[0]!r}")
    return data


def write_private(path, data):
    """Write JSON to `path` through a new temporary file (mode 0600, no link), then replace `path` atomically."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)  # a temporary file of an ended process with the same pid
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def ledger_update(space, change, wait=LEDGER_LOCK_SECONDS):
    """Run `change(data)` under the lock of the ledger of `space`, write the data, and return the value of `change`.

    A failure to lock (after `wait` seconds), read or write raises LedgerError; the file then keeps its earlier content.
    """
    with ledger_locked(space, wait) as folder:
        data = ledger_read(space)
        result = change(data)
        now = time.time()
        old = [k for k, t in data["tasks"].items() if t.get("state") in TASK_FINAL
               and now - max(t.get("registered_at") or 0, (t.get("collected") or t.get("stopped") or {}).get("at") or 0)
               > LEDGER_KEEP_SECONDS]
        for key in old:
            del data["tasks"][key]
        duty_prune(data, now)
        try:
            write_private(os.path.join(folder, "tasks.json"), data)
        except OSError as exc:
            raise LedgerError(f"cannot write the ledger of {space}: {exc}") from exc
        for key in old:  # the file no longer names them: their prompt, output and outcome files go too
            if re.fullmatch(r"[0-9a-f]{16}", key):
                shutil.rmtree(os.path.join(folder, "tasks", key), ignore_errors=True)
        return result


# ---------------------------------------------------------------------------
# The duty book: the key `duties` of the ledger file, {name: row}. A duty is one open point of the coordinator: what is
# open, the next step, and the proof that closes it. It sits beside `tasks`, so a task and its next step go into the
# file in one write, and a script that does not know the key keeps it. No function deletes an open row. A refused duty
# raises DutyRefused inside the change of ledger_update: then nothing is written.
# ---------------------------------------------------------------------------
DUTY_KINDS = ("step", "decision", "limit", "question", "wait", "lesson", "word")
DUTY_KEEP_SECONDS = 14 * 86400  # a closed duty leaves the file after this time; an open one never leaves
DUTY_LIMITS = {"text": 2000, "then": 1000, "until": 200}  # characters
DUTY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


class DutyRefused(Exception):
    """The duty book refuses the change. Nothing was written."""


def duty_value(field, value):
    """The checked text of a field of a duty, or None when the caller gave none."""
    limit = DUTY_LIMITS[field]
    if value is None:
        return None
    text = value.strip()
    if not text:
        raise DutyRefused(f"the field {field} is empty")
    if len(text) > limit:
        raise DutyRefused(f"the field {field} has {len(text)} characters; the limit is {limit}")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise DutyRefused(f"the field {field} is not valid UTF-8") from None
    return text


def duty_name(name):
    if name is not None and not DUTY_NAME.fullmatch(name):
        raise DutyRefused(f"{name!r} is no duty name: use 1 to 64 letters, digits, dots, hyphens and underscores, and "
                          "start with a letter or a digit")
    return name


def duty_rows(data):
    """The sound rows of the duty book of ledger data, without those of duty_damage. A damaged book is refused, so that
    no write replaces it."""
    rows = data.get("duties", {})
    if not isinstance(rows, dict):
        raise DutyRefused("the duty book in the ledger is damaged: `duties` is not an object of rows")
    return {name: row for name, row in rows.items() if _sound_duty(name, row)}


def _sound_duty(name, row):
    """True when the row has the ID of its key and each field that a script uses has its type. A missing field counts as
    none; a list is never null, and a closed row has the time of its close."""
    def time_ok(at):
        return type(at) in (int, float) and 0 <= at < 1e11  # a time that a script can calculate with
    return (isinstance(row, dict) and row.get("id") == name
            and all(row.get(field) is None or isinstance(row[field], str) for field in ("text", "then", "until"))
            and all(isinstance(row.get(field, []), list) for field in ("tasks", "history"))
            and all(isinstance(key, str) for key in row.get("tasks", []))
            and (row.get("at") is None or time_ok(row["at"]))
            and (row.get("closed") is None or isinstance(row["closed"], dict) and time_ok(row["closed"].get("at"))))


def duty_damage(data):
    """The names of the damaged rows. Each stays in the file as it is, and no script uses or changes it."""
    sound = duty_rows(data)
    return sorted(set(data.get("duties", {})) - set(sound))


def duty_open(data, name):
    """The open row `name`. A name with no row, a closed one or a damaged one is refused."""
    row = duty_rows(data).get(name)
    if name in duty_damage(data):
        raise DutyRefused(f"the duty {name!r} is damaged: repair its row in the ledger file by hand")
    if row is None:
        raise DutyRefused(f"no duty {name!r} in the duty book")
    if row.get("closed"):
        raise DutyRefused(f"the duty {name!r} is closed; use a new name")
    return row


def duty_writer(me, space, opener=None):
    """None when the terminal `me` (an `hc get` record with its address) is a coordinator of `space`, else the cause.
    The handoff guard is a separate check: before the lock and again under it."""
    record = core_record(me, opener) or {}
    if (is_retired(me) or task_role_terminal(me) or record.get("role") != "coordinator"
            or record.get("workspace_id") != space or (me.get("labels") or {}).get("herdr.space") != space):
        return (f"only a live coordinator of the space {space} writes a duty, and {me.get('address')} holds no such "
                "record (init.py writes it for the first coordinator)")
    return None


def duty_add(data, name, kind, text, by, now, then=None, until=None, tasks=(), typed=False):
    """Add an open row and return its name. `by`: the pane and its creation time. An existing name is refused.
    `typed`: the text of a hook, which stays as it came (owner_words.py cuts it)."""
    if kind not in DUTY_KINDS:
        raise DutyRefused(f"{kind!r} is no duty kind: {', '.join(DUTY_KINDS)}")
    duty_rows(data)  # a damaged book is refused
    if duty_name(name) is None:
        name = f"d-{uuid.uuid4().hex[:10]}"
    if name in data.get("duties", {}):
        raise DutyRefused(f"the duty {name!r} exists already")
    row = {"id": name, "kind": kind, "text": text if typed else duty_value("text", text), "then": duty_value("then", then),
           "until": duty_value("until", until), "tasks": list(tasks), "by": by, "at": now, "history": [], "closed": None}
    if row["text"] is None:
        raise DutyRefused("a duty needs a text")
    data.setdefault("duties", {})[name] = row
    return name


def duty_for_step(data, name):
    """The open row `name` for a task or a next step. A note of a typed text is refused: it is no duty until it is sorted."""
    row = duty_open(data, name)
    if row.get("kind") == "word" and row.get("auto"):
        raise DutyRefused(f"the row {name!r} is a note of a typed text and takes no task and no next step: sort it first "
                          "(duty.py sort), then use the new row")
    return row


def duty_then(row, then, by, now):
    """Set the next step of an open row. The earlier value goes into `history`, with the time of its replacement."""
    then = duty_value("then", then)
    if then is not None and then != row.get("then"):
        row.setdefault("history", []).append({"field": "then", "value": row.get("then"), "at": now, "by": by})
        row["then"] = then


def duty_task(data, key, name, then, text, by, now):
    """Join the task `key` to its duty, in the write of the task. Return the row.

    With no name, a task that has one open duty keeps it (a second wait on the task); else a new row starts."""
    if duty_name(name) is None:
        mine = [n for n, row in duty_rows(data).items() if not row.get("closed") and key in (row.get("tasks") or ())]
        name = mine[0] if len(mine) == 1 else None
    if name is None or name not in duty_rows(data):
        name = duty_add(data, name, "step", text, by, now, then=then, tasks=[key])
        return data["duties"][name]
    row = duty_for_step(data, name)
    if key not in row.setdefault("tasks", []):
        row["tasks"].append(key)
    duty_then(row, then, by, now)
    return row


def duty_steps(data):
    """{task key: [(duty name, next step)]} of the open duties that have a next step."""
    steps = {}
    for name, row in duty_rows(data).items():
        for key in (row.get("tasks") or ()) if row.get("then") and not row.get("closed") else ():
            steps.setdefault(key, []).append((name, row["then"]))
    return steps


def duty_words(data):
    """The number of open words with no task and no next step: those that `sort` and `close --proof none` accept."""
    return sum(row.get("kind") == "word" and not (row.get("closed") or row.get("tasks") or row.get("then"))
               for row in duty_rows(data).values())


def duty_prune(data, now):
    """Remove each row that was closed more than DUTY_KEEP_SECONDS ago. It runs in each ledger write, so a damaged book
    or row stays as it is and never stops the write of a task."""
    rows = data.get("duties")
    for name, row in list(rows.items()) if isinstance(rows, dict) else ():
        if _sound_duty(name, row) and row.get("closed") and now - row["closed"]["at"] > DUTY_KEEP_SECONDS:
            del rows[name]


def task_dir(space, key):
    """The private folder of one task: its prompt, output, stderr and outcome files."""
    if not re.fullmatch(r"[0-9a-f]{16}", key or ""):
        raise LedgerError(f"bad task key {key!r}")
    return private_dir(os.path.join(private_dir(os.path.join(private_dir(ledger_dir(space)), "tasks")), key))


# The paths of task_files: the watcher of a task joins its output file to dir, writes stdout, appends to stderr and
# publishes into outcome; a send reads prompt.
TASK_FILES = ("dir", "prompt", "stdout", "stderr", "outcome")


def task_files(space, key):
    folder = task_dir(space, key)
    return {"dir": folder, "prompt": os.path.join(folder, "prompt.md"), "stdout": os.path.join(folder, "stdout.txt"),
            "stderr": os.path.join(folder, "stderr.txt"), "outcome": os.path.join(folder, "outcome.json")}


def new_task_key():
    return uuid.uuid4().hex[:16]


def _mac_process(pid, running=False):
    """Parent PID and start time on macOS. ps lstart loses fractions of a second and can miss PID reuse.
    `running`: None also for a stopped process."""
    if type(pid) is not int or not 1 < pid <= 2**31 - 1:
        return None
    import ctypes
    import struct

    # sys/proc_info.h, PROC_PIDTBSDINFO (3): 12 words, comm and name, 6 words, start seconds and microseconds.
    layout = struct.Struct("=12I16s32s6I2Q")
    buf = ctypes.create_string_buffer(layout.size)
    try:
        info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
        if info(pid, 3, ctypes.c_uint64(0), buf, len(buf)) != len(buf):
            return None
    except (OSError, AttributeError):
        return None
    fields = layout.unpack(buf.raw)
    # pbi_pid, pbi_status (4 SSTOP, 5 SZOMB), start seconds
    if fields[3] != pid or fields[1] == 5 or (running and fields[1] == 4) or not fields[-2]:
        return None
    return fields[4], f"{fields[-2]}.{fields[-1]:06d}"


def process_start(pid, running=False):
    """The process start (Linux ticks or macOS timestamp), or None for an unreadable or ended process.
    `running`: None also for a stopped process (SIGSTOP, Ctrl+Z, a debugger)."""
    if sys.platform == "darwin":
        info = _mac_process(pid, running=True) if running else _mac_process(pid)
        return info[1] if info else None
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            fields = f.read().rsplit(")", 1)[1].split()
    except (OSError, IndexError):
        return None
    if not fields or fields[0] == "Z" or (running and fields[0] in ("T", "t")) or len(fields) < 20:
        return None
    return fields[19]


def boot_id():
    if sys.platform == "darwin":
        code, _, raw = _run_json(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], 5)
        try:
            return str(uuid.UUID(raw)) if code == 0 else None
        except ValueError:
            return None
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def this_process():
    """The identity of this process for a watcher entry: pid, start time, boot and host."""
    return {"pid": os.getpid(), "start": process_start(os.getpid()), "boot": boot_id(), "host": socket.gethostname()}


def absent_pid(pid):
    """Signal zero checks existence without sending a signal. A hidden PID is not a confirmed exit."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def process_alive(proc):
    """True for a live match, False for no claim or a mismatch, None for an uncertain macOS read."""
    if not isinstance(proc, dict) or not isinstance(proc.get("pid"), int) or proc["pid"] <= 1:
        return False
    if sys.platform == "darwin":
        if proc["pid"] > 2**31 - 1:
            return None
        if not proc.get("boot") or not proc.get("start"):
            return False if absent_pid(proc["pid"]) else None
        boot = boot_id()
        if not boot:
            return None
        if boot != proc["boot"]:
            return False
        start = process_start(proc["pid"])
        if not start:
            return False if absent_pid(proc["pid"]) else None
        if start != proc["start"]:
            return False
        # A hostname can change on the same boot. Never signal an unverified watcher.
        return True if proc.get("host") == socket.gethostname() else None
    if proc.get("host") != socket.gethostname() or proc.get("boot") != boot_id():
        return False
    start = process_start(proc["pid"])
    return start is not None and start == proc.get("start")


# The form of boot_id(): a UUID in lower case (Linux boot_id, and str(uuid.UUID) on macOS). An upper-case copy differs
# from the live value without a new boot.
BOOT_FORM = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def start_form():
    """The form of a process start that process_start writes on this platform: Linux clock ticks, macOS
    `<seconds>.<microseconds>` (_mac_process). Each integer part has its canonical decimal form, with no leading zero:
    the text compare of process_ended counts a padded copy of a live start as another process."""
    whole = r"(?:0|[1-9][0-9]*)"
    return re.compile(whole + r"\.[0-9]{6}" if sys.platform == "darwin" else whole)


def process_ended(proc):
    """True only for a proven end of the process `proc` (an identity of this_process()): an identity of this host whose
    boot is over, or on the same boot a PID that is gone or has another start time. False for a live match. None when
    the identity or a read cannot prove it: a missing field, a field of another type or form (a boot that is no UUID,
    a start that is not in the canonical form of this platform), another host name, an unreadable boot or process. A
    damaged record differs from each live value, so a mismatch counts only for fields in the form of the writer."""
    if (not isinstance(proc, dict) or type(proc.get("pid")) is not int or not 1 < proc["pid"] <= 2**31 - 1
            or not isinstance(proc.get("boot"), str) or not BOOT_FORM.fullmatch(proc["boot"])
            or not isinstance(proc.get("start"), str) or not start_form().fullmatch(proc["start"])
            or proc.get("host") != socket.gethostname()):
        return None
    boot = boot_id()
    if not boot:
        return None
    if boot != proc["boot"]:
        return True
    start = process_start(proc["pid"])
    if start is None:
        return True if absent_pid(proc["pid"]) else None  # a zombie or a hidden process is no proven end
    return start != proc["start"]


def task_terminal(task, need_live=False, get=None):
    """(problem, terminal) for the terminal of a ledger task. `problem` is None when the live terminal matches the record.

    The record counts only when the live terminal has the same creation time (its generation), parent, space and role,
    a role label (when the terminal has one) equal to the recorded role, and a turn count that is not below the turn of
    the send. A label or a display name gives no authority. `need_live`: a terminal that is not live is a problem too
    (a wait reads the pane). `get` reads a terminal (core_get, or a cache of it).
    """
    state, term = (get or core_get)(task.get("pane"))
    if state == "not_found":
        return "the terminal is gone", None
    if state != "ok":
        return f"the terminal could not be read ({state})", None
    if term.get("created_ms") != task.get("created_ms"):
        return "the address names another terminal now (its creation time differs from the record)", term
    if term.get("parent") != task.get("parent"):
        return "the parent of the terminal differs from the record", term
    if (term.get("labels") or {}).get("herdr.space") != task.get("space"):
        return "the terminal is in another space now", term
    label = (term.get("labels") or {}).get("skill.role")
    if core_role(term) != task.get("role") or (label and label != task.get("role")):
        return "the role of the terminal differs from the record", term
    turn, sent = term.get("turn"), task.get("sent_turn")
    if isinstance(sent, int) and (not isinstance(turn, int) or turn < sent):
        return "the turn count of the terminal is below the turn of the send", term
    if need_live and term.get("state") != "live":
        return f"the terminal is not live (state {term.get('state')})", term
    return None, term


# The turn counter of herdr-core (crates/herdr-core/src/status.rs, end_turn): `turn` rises by one each time the status
# leaves `working`, to done, idle, blocked or a program end. It does not rise when work starts. So a turn that starts at
# count N ends at N + 1, a card that stops it also counts (blocked at N + 1), and the work after the card keeps N + 1
# and ends at N + 2.
def task_end_turn(task):
    """The turn count at the end of the task turn, or None when no count is known: `wait_turn` (set at the start of a
    wait, and moved on by a card in the task turn), else one more than `sent_turn` (the count when the task was typed)."""
    wait, sent = task.get("wait_turn"), task.get("sent_turn")
    if isinstance(wait, int):
        return wait
    return sent + 1 if isinstance(sent, int) else None


def task_wait_end(task, term):
    """(end, problem) at the start of a wait: `end` is the turn count at which the turn that the wait reads ends.

    A terminal is busy when its status is working or blocked. Each other status (idle, done, or any other) is at rest:
    herdr-core counted the end of the turn when the status left working. `task` None (a new wait-only task): a busy
    terminal ends its turn at one more than its count; a terminal at rest ended its last turn at its count. A task row
    needs its end count (task_end_turn), and the live terminal must still be in the task turn: busy one below the end
    (the turn runs), at rest at the end (the turn ended), blocked at the end (a card stopped the task turn: its work
    after the card ends one later), or, when the last outcome of the task was that card, working at the end (the work
    after the card runs), at rest one above the end (that work ended before this wait) or blocked one above the end (a
    second card stopped that work: the work after it ends one later again). Each other state is another turn. After
    that card, more turns can be one more approval or a later turn: the count does not tell them apart.
    """
    turn, state = term.get("turn"), (term.get("status") or {}).get("state")
    if not isinstance(turn, int):
        return None, "the terminal reports no turn count"
    busy = state in ("working", "blocked")
    if task is None:
        return turn + 1 if busy else turn, None
    end = task_end_turn(task)
    if end is None:
        return None, "the task has no turn count of its send or of a wait, so no wait can be matched to it"
    outcome = task.get("outcome") or {}
    card = outcome.get("status") == "blocked" and outcome.get("turn") == end
    if turn == end - 1 and busy or turn == end and not busy:
        return end, None
    if turn == end and (state == "blocked" or card) or turn == end + 1 and card and not busy:
        return end + 1, None
    if turn == end + 1 and card and state == "blocked":
        return end + 2, None
    if turn < end:
        return None, "no turn ran in the pane after the send"
    if card:
        return None, ("more turns ran in the pane after the card of the task turn: one more approval of the task or a "
                      "later turn, and the turn count does not tell which")
    return None, "a later turn ran in the pane after the task turn"


def turn_problem(task, term):
    """None when the live turn count of the terminal is the end of the task turn (task_end_turn), else the cause. A
    reply is taken only then. With no count there is no check."""
    end = task_end_turn(task)
    if end is None:
        return None
    turn = term.get("turn")
    if not isinstance(turn, int):
        return "the terminal reports no turn count"
    if turn > end:
        return "a later turn ran in the pane after the task turn"
    if turn < end:
        return "the task turn has not ended: the turn count of the terminal is below its end"
    return None


def task_turn_problem(task, term, outcome=None):
    """turn_problem for a stored reply: the turn count of the outcome (its watcher read it then) must be the end of the
    task turn, and the live terminal may not show another turn since. Without a count in the outcome, the live
    terminal decides."""
    got = (outcome or {}).get("turn")
    if not isinstance(got, int):
        return turn_problem(task, term)
    if term.get("turn") != got:
        return "the turn count of the terminal changed after the reply was stored"
    return turn_problem(task, {"turn": got, "status": {"state": (outcome or {}).get("status")}})


def task_session_id(term):
    """The session identity of the agent of a terminal, when the core gives one: the Claude Code session id that its
    process wrote (claude_core_session). None for other agents: the core names no transcript for them."""
    if core_harness(term) != "claude":
        return None
    foreground = term.get("foreground") or {}
    return claude_core_session(foreground.get("pid") or term.get("pid"))


def task_session_problem(task, term, field):
    """The cause when the session identity bound in `task[field]` (at the send or at the start of the wait) is not the
    live one, or cannot be read now. None when nothing was bound."""
    bound = task.get(field)
    if not bound:
        return None
    now = task_session_id(term) if term else None
    if not now:
        return "the session of the agent in the pane cannot be read, so the reply cannot be matched to the task"
    return None if now == bound else "the agent in the pane runs another session than at the send"


def task_send_state(output):
    """From the output of ask.py: "not_sent" or "blocked" (sent, then stopped) by its marker line, else None."""
    for line in (output or "").partition("--- screen tail ---")[0].splitlines():  # the screen tail can quote any text
        if line.startswith(CONTRACT["ask"]["not_sent_line_prefix"]):
            return "not_sent"
        if line.startswith(CONTRACT["ask"]["blocked_line_prefix"]):
            return "blocked"
    return None


def no_reply_line(output):
    """The marker line of ask.py that says why its output (exit 0) holds the screen and no reply, else None."""
    lines = tuple(CONTRACT["ask"][name] for name in ("no_new_reply_line", "no_transcript_line",
                                                     "unreadable_transcript_line"))
    for line in output.splitlines():
        if line in ("--- reply ---", "--- screen tail ---"):  # the text below can quote any line
            return None
        if marker := next((marker for marker in lines if line.startswith(marker)), None):
            return marker
    return None


def card_seconds(screen):
    """The seconds until the permission card at the end of the screen ends by itself (contract.json,
    watch.self_ending_card), or None without such a card."""
    found = re.search(CONTRACT["watch"]["self_ending_card"]["box"], screen or "", re.MULTILINE)
    return int(found[1] or 0) * 60 + int(found[2]) if found else None


TASK_CAUSES = {
    2: ("the watcher could not reach the pane, or the pane ended",
        "check the pane with panes.py and read the stderr file of the task; do not send the task again"),
    3: ("the pane worked on another turn, so nothing was sent", "send the task one time when the pane is idle, or close it"),
    5: ("no turn started after the send", "read the screen with last-reply.py before any input"),
    6: ("the reply is an API error", "read the work of the pane; send the task again only in a new pane"),
    124: ("the deadline passed while the pane still works",
          "wait again with herdr_watch_start wait_only (or ask.py --wait-only); never send the task again"),
}


def task_cause(code, send=None):
    """(cause, decision) for a watcher that ended with `code`; `send` is the task_send_state of its output."""
    if code == CONTRACT["ask"]["exit"]["blocked"]["code"]:
        if send == "not_sent":
            return ("the pane waited on a question before the send; nothing was sent",
                    "show the screen text to the owner; after the decision, send the task one time")
        return ("the pane waits on a question or an approval", "show the screen text to the owner; do not answer it "
                "yourself; after the decision, wait again with herdr_watch_start wait_only")
    if code == CONTRACT["ask"]["exit"]["usage"]["code"] and send == "not_sent":  # the handoff guard of ask.py
        return ("a handoff retired the sender or is pending, so the send was refused; nothing was sent",
                "the coordinator that owns the work sends the task one time as a new task")
    return TASK_CAUSES.get(code, (f"the watcher ended with exit {code}", "read the output and stderr files of the task"))


def task_apply_outcome(task, outcome):
    """Put the outcome of an ended watcher into the task: ready on exit 0, else blocked with the cause and decision."""
    task["outcome"], task["watcher"] = outcome, None
    task.pop("delivery", None)  # a new outcome was shown to no one yet
    if task.get("send") == "sending":  # ask.py ended before it wrote the receipt
        busy = CONTRACT["ask"]["exit"]["busy"]["code"]
        task["send"] = "not_sent" if outcome.get("exit") == busy or outcome.get("send") == "not_sent" else "uncertain"
    if outcome.get("exit") == 0:
        task["state"], task["cause"], task["decision"] = "ready", None, None
    else:
        task["state"] = "blocked"
        task["cause"], task["decision"] = outcome.get("cause") or task_cause(outcome.get("exit"), outcome.get("send"))


def task_publish(space, key, outcome, files):
    """Write the outcome file of the task first, then the ledger. Return True when the ledger has it.

    Each outcome gets an id: a delivery and its acknowledgment name it, so an older notice never stands for a newer
    reply. A failed ledger write keeps the outcome file: the next collect or re-arm takes the outcome from it, so no
    reply is lost. A stopped or collected task keeps its state, and only the watcher that holds the task publishes.
    """
    outcome.setdefault("id", new_task_key())
    try:
        write_private(files["outcome"], outcome)
    except (OSError, KeyError, TypeError) as exc:
        warn(f"warning: cannot write the outcome file of task {key}: {exc}")

    def change(data):
        task = data["tasks"].get(key)
        if task and task.get("state") not in TASK_FINAL and task.get("watcher") == outcome.get("watcher"):
            task_apply_outcome(task, outcome)
    try:
        ledger_update(space, change)
        return True
    except LedgerError as exc:
        warn(f"warning: the outcome of task {key} is in its outcome file, not in the ledger: {exc}")
        return False


def wait_snapshot(task):
    """Identity of one attempt, independent of whether its watcher is still running at takeover."""
    return {field: task.get(field) for field in ("key", "pane", "created_ms", "result", "deadline", "attempt")}


def handoff_wait(task):
    """An open wait or an interrupted watcher, not an explicit stop or a question awaiting a decision."""
    if task.get("state") != "sent" and not (
            task.get("state") == "blocked" and (task.get("outcome") or {}).get("exit") in (129, 143)):
        return None
    if (task.get("role") not in TASK_ROLES or task.get("send") not in ("sent", "none", "sending")
            or type(task.get("created_ms")) not in (int, float) or type(task.get("deadline")) not in (int, float)
            or task["deadline"] <= time.time() or not re.fullmatch(r"[0-9a-f]{16}", task.get("key") or "")):
        return None
    return wait_snapshot(task)


RECHECK_PAUSE = 0.5  # seconds between the two reads of handoff_recheck after a read error
# The whole time of the reads of handoff_recheck. It runs under the ledger lock, so it stays well below the lock wait of
# the other writers (LEDGER_LOCK_SECONDS).
RECHECK_SECONDS = 5


def retired_path(pane):
    return record_path(pane) + ".retired"


class HandoffRefused(Exception):
    """A check under a lock found a retired caller or an unverified handoff. Its argument is the refusal."""


def handoff_status(pane, record, core, live=None):
    """The authorization of the handoff tag of `record` (handoff_attempt.authorization). A successor that once passed
    the marker check keeps its authority when its attempt file or journal is gone (an archive moves them): its record
    then names the attempt in handoff_committed. A pending or other unverified state never uses that field."""
    import handoff_attempt
    status = handoff_attempt.authorization(pane, record, core, live)
    key = record.get("handoff_attempt")
    if status != "unverified" or not isinstance(key, str) or record.get("handoff_committed") != key:
        return status
    try:
        file = record["handoff_file"]
        if not handoff_attempt.attempt_path(file, key).exists() or not handoff_attempt.journal_path(file).exists():
            return "authorized"
    except (OSError, TypeError, ValueError, KeyError):
        pass  # A record without a readable handoff file keeps the status of the attempt check.
    return status


def handoff_refusal(found, remember=True, live=None):
    """None when the caller may change state. Else (stream, line): a retired caller, or a pending or unverified handoff.

    With `remember`, a successor that passes the marker check writes handoff_committed into its own record one time
    (handoff_status). `live`: a fresh read of the calling terminal (herdr-core) for the marker check, so that the check
    reads no terminal itself (handoff_recheck runs under the ledger lock)."""
    core = found["backend"] == "core"
    pane = found.get("terminal") if core else os.environ.get("HERDR_PANE_ID")
    if not pane:
        return None
    if core:
        retired = is_retired(found.get("record"))
    else:
        try:
            os.lstat(retired_path(pane))
            retired = True
        except FileNotFoundError:
            retired = False
        except OSError:
            retired = True  # An unreadable exclusion cannot authorize a change.
    if retired:
        return "out", f"role={RETIRED_ROLE} pane={pane} status=refused: retired coordinator"
    labels = ((found.get("record") or {}).get("labels") or {}) if core else {}
    tag = labels.get("skill.handoff")
    status = "unverified"
    try:
        with open(record_path(pane), "rb") as f:
            record = json.load(f)
    except FileNotFoundError:
        record = None if os.path.lexists(record_path(pane)) else {}
    except (OSError, ValueError, RecursionError):
        record = None
    if isinstance(record, dict):
        if core and "handoff_attempt" in record and _same_core_generation(found["record"], record) is False:
            record = {}  # The address was reused. The live label still counts.
        if "handoff_attempt" not in record and "skill.handoff" not in labels:
            return None
        key = record.get("handoff_attempt")
        if key and (tag is None or tag == key):
            status = handoff_status(pane, record, core, live=live if core else None)
            if status == "authorized":
                if remember and record.get("handoff_committed") != key and read_record(pane) == record:
                    with contextlib.suppress(OSError):
                        write_record(pane, dict(record, handoff_committed=key))
                return None
        tag = tag or key
    key = tag if isinstance(tag, str) and re.fullmatch("[0-9a-f]{32}", tag) else "<id>"
    message = ("A handoff is pending. Wait for the work prompt." if status == "pending" else
               "Cannot verify the handoff. Stop and check the records. See recovery in SPAWN.md.")
    return "err", f"{message} Inspect handoff.py --reconcile --attempt {key}."


def refuse_handoff(refusal, script):
    stream, line = refusal
    print(line, file=sys.stdout if stream == "out" else sys.stderr, flush=True)
    sys.exit(CONTRACT["handoff"]["pending_exit"][script])


def require_handoff_ready(found, script):
    """Refuse retired callers and uncommitted candidates before any mutation. `handoff.py --check-caller` writes
    nothing, so the handoff check never writes the record."""
    refusal = handoff_refusal(found, remember=script != "handoff")
    if refusal:
        refuse_handoff(refusal, script)


def handoff_recheck(found, duty_space=None):
    """handoff_refusal for a fresh read of the calling terminal, for a check under a lock (herdr-core only). With
    `duty_space`, the fresh read must also show the same live terminal (by its creation time) as a duty writer of that
    space (duty_writer).

    A read error gets one more read after a short pause. A second error refuses: the caller can be retired now. Both
    reads and the pause share RECHECK_SECONDS, because the caller holds the ledger lock. The marker check uses the
    fresh read: no other read of a terminal or a socket runs under the lock."""
    end = time.monotonic() + RECHECK_SECONDS
    state, live = core_get(found.get("terminal"), timeout=(RECHECK_SECONDS - RECHECK_PAUSE) / 2)
    if state == "error":
        time.sleep(RECHECK_PAUSE)
        left = end - time.monotonic()
        if left > 0:
            state, live = core_get(found.get("terminal"), timeout=left)
    if state != "ok":
        return "err", ("Cannot verify the handoff: the calling terminal cannot be read. Nothing was changed. "
                       "Stop and check the records.")
    if duty_space is not None and (live.get("state") != "live" or live.get("created_ms") != found["record"].get("created_ms")):
        return "err", "The calling terminal ended or was replaced. Nothing was written."
    refusal = handoff_refusal(dict(found, record=live), live=live)
    problem = None if refusal or duty_space is None else duty_writer(live, duty_space)
    return ("err", f"{problem}. Nothing was written.") if problem else refusal


def _journal_successor(record, owner, mine, wait=None):
    """True when the handoff journal beside the handoff file of `record` records a chain of accepted handoffs from
    the terminal `owner` to the terminal `mine` (dicts with address and created_ms), and the last step starts at the
    pane that spawned `mine` (record owner). An entry that names the generations of its panes (old_created_ms,
    new_created_ms) counts only for those generations."""
    path = record.get("handoff_file")
    start, end = owner.get("address"), mine.get("address")
    if not isinstance(path, str) or not isinstance(start, str) or not start:
        return False
    edges = {}
    import handoff_attempt
    try:
        with open(handoff_attempt.journal_path(path), "rb") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(entry, dict) and entry.get("status") == "recorded"
                        and isinstance(entry.get("old_pane_id"), str) and isinstance(entry.get("new_pane_id"), str)):
                    if "requires_commit" in entry or "attempt" in entry:
                        if not handoff_attempt.committed_edge(path, entry, line):
                            continue
                    edges[entry["old_pane_id"]] = entry  # the last accepted handoff of a pane counts
    except OSError:
        return False
    pane, seen, created = start, set(), owner.get("created_ms")
    while pane in edges and pane not in seen:
        seen.add(pane)
        entry = edges[pane]
        old_ms, new_ms = entry.get("old_created_ms"), entry.get("new_created_ms")
        if old_ms is not None and created is not None and old_ms != created:
            return False  # the edge belongs to another terminal at this address
        pane, before, created = entry["new_pane_id"], pane, new_ms
        if pane == end:
            if wait is not None:
                # A recovery command is for this accepted handoff and this attempt, not a later wait on the same pane.
                waits = entry.get("open_waits")
                if (entry.get("space") != wait.get("space") or not old_ms or not new_ms
                        or not isinstance(waits, list) or wait_snapshot(wait) not in waits):
                    return False
            if "handoff_attempt" in record and (not entry.get("requires_commit")
                                                or record["handoff_attempt"] != entry.get("attempt")):
                return False
            return record.get("owner_pane_id") == before and (new_ms is None or new_ms == mine.get("created_ms"))
    return False


def task_role_terminal(terminal):
    """True when the live terminal shows a task role: the label skill.role or the role in its name
    (`<project>-<role>-<n>`). Such a terminal holds no coordinator authority, whatever record its address has."""
    labels = terminal.get("labels") or {}
    named = re.search(r"-([a-z]+)-[0-9A-Za-z]+$", terminal.get("name") or "")
    return labels.get("skill.role") in TASK_ROLES or bool(named and named.group(1) in TASK_ROLES)


def task_authority(task, me, get=None, *, handoff=False, allow_ended=True):
    """(ok, why): may the terminal `me` (an `hc get` record with its address) read and act for this ledger task?

    Yes for the owner terminal itself (same address and creation time). Another pane needs a valid coordinator record
    of the same space (init.py or spawn.py wrote it for this terminal), no task role on its live terminal, and one of:
    (a) the handoff journal of its handoff file names it as the accepted successor of the owner; (b) the owner
    terminal has ended (gone, not live, or its address names another terminal now). Each other case is a blocker.
    A handoff snapshot excludes (b). Its recovery command requires (a) with the exact recorded wait.
    `get` reads a terminal (core_get, or a cache of it).
    """
    owner = task.get("owner") or {}
    mine = me.get("address")
    if is_retired(me):
        return False, "a retired coordinator cannot act on a task"
    record = core_record(me) or {}
    if "handoff_attempt" in record or "skill.handoff" in (me.get("labels") or {}):
        if handoff_status(mine, record, True, live=me) != "authorized":
            return False, "the coordinator handoff is pending or unverified"
    if not handoff and owner.get("address") == mine and owner.get("created_ms") == me.get("created_ms"):
        return True, "owner"
    space = task.get("space")
    if (record.get("role") != "coordinator" or record.get("workspace_id") != space
            or task_role_terminal(me) or (me.get("labels") or {}).get("herdr.space") != space):
        return False, f"this pane is not the owner {owner.get('address')} and holds no coordinator record of the space"
    if _journal_successor(record, owner, me, task if handoff else None):
        return True, "the handoff journal names this pane as the accepted successor of the owner"
    if handoff or not allow_ended:
        return False, "no accepted handoff assigns this open wait to this pane"
    state, term = (get or core_get)(owner.get("address"))
    if state == "not_found" or (state == "ok" and (term.get("state") != "live"
                                                    or term.get("created_ms") != owner.get("created_ms"))):
        return True, "the owner terminal has ended, and this pane holds the coordinator record of the space"
    if state == "ok":
        return False, f"the owner {owner.get('address')} is live, and no accepted handoff names this pane"
    return False, f"the owner {owner.get('address')} could not be read ({state})"


def spawn_owner(term, record, get=None):
    """The owner of a task pane for task_authority, from the record of spawn.py (owner_pane_id), or None.

    A live terminal at that address counts as the owner only when it is older than the task pane: a newer one is
    another terminal, so the owner has ended (created_ms -1 then matches no terminal).
    """
    address = (record or {}).get("owner_pane_id")
    if not isinstance(address, str) or not address:
        return None
    state, owner = (get or core_get)(address)
    created = owner.get("created_ms") if state == "ok" else None
    if not isinstance(created, int) or not isinstance(term.get("created_ms"), int) or created > term["created_ms"]:
        created = -1
    return {"address": address, "created_ms": created}


def workspace_label(workspace_id):
    code, data, raw = herdr("workspace", "list")
    if data and not error_code(data):
        for w in data["result"]["workspaces"]:
            if w["workspace_id"] == workspace_id:
                return w.get("label") or workspace_id
    return workspace_id


class HerdrListError(OSError):
    """A failed list cannot tell a launcher which names or tabs are free."""


def _herdr_list(kind, *scope, strict):
    code, data, _ = herdr(kind, "list", *scope)
    result = data.get("result") if isinstance(data, dict) else None
    items = result.get(f"{kind}s") if isinstance(result, dict) else None
    if code == 0 and not error_code(data) and isinstance(items, list):
        return items
    if strict:
        raise HerdrListError(f"herdr {kind} list failed")
    return []


def tabs(workspace_id, *, strict=False):
    return _herdr_list("tab", "--workspace", workspace_id, strict=strict)


def panes(workspace_id, *, strict=False):
    scope = ("--workspace", workspace_id) if workspace_id else ()
    return _herdr_list("pane", *scope, strict=strict)


def live_agents(*, strict=False):
    return _herdr_list("agent", strict=strict)


def project_slug(label):
    slug = re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-") or "ws"
    if not slug[0].isalpha():
        slug = "w" + slug
    return slug


def make_name(label, role, agents):
    """<project>-<role>-<n>. n is one above the highest live number for this project and role."""
    # The project part has the same length for each role, so all names of a project align.
    room = NAME_MAX - max(len(r) for r in ROLES) - 4  # "-role-" and up to 2 digits
    project = project_slug(label)[:room].strip("-")
    stem = f"{project}-{role}-"
    used = [0]
    for a in agents:
        n = a.get("name") or ""
        if n.startswith(stem) and n[len(stem):].isdigit():
            used.append(int(n[len(stem):]))
    return f"{stem}{max(used) + 1}"


def say_name(name, where=None):
    """The name of a pane for the owner (`say`), or None. The one place of this rule.

    A name `<project>-<role>-<n>` gives `<project>/<role><n>`; a coordinator gives `<project>/coordinator`
    with no number. Else a herdr-core `where` label `<space> / <tab>` gives `<space>/<tab>`.
    """
    match = re.fullmatch(r"(.+)-(%s)-([0-9]+)" % "|".join(ROLES), name) if isinstance(name, str) else None
    if match:
        project, role, number = match.groups()
        return f"{project}/{role}" if role == "coordinator" else f"{project}/{role}{number}"
    if isinstance(where, str) and " / " in where:
        space, tab = (part.strip() for part in where.split(" / ", 1))
        if space and tab:
            return f"{space}/{tab}"
    return None


def pane_shown(address, name=None, where=None):
    """An address with its `say` name for a status line: `t17m (tenant-pi/worker1)`, else the address alone."""
    say = say_name(name, where)
    return f"{address} ({say})" if say else address


def pane_label(name, harness=None, model=None, thinking=None):
    """The first word is the agent name. The second word is for the human reader."""
    if not harness:
        return name
    if not model:
        return f"{name} {harness}:default/{thinking}" if thinking else f"{name} {harness}"
    short = model.split("/")[-1]
    return f"{name} {harness}:{short}/{thinking}" if thinking else f"{name} {harness}:{short}"


def place_role_tab(workspace_id, tab_id, role):
    """Keep role tabs at the front in the order of ROLES. The coordinator tab is tab 1."""
    rank = ROLES.index(role)
    index = 0
    for t in tabs(workspace_id):
        if t["tab_id"] == tab_id:
            continue
        if t.get("label") in ROLES and ROLES.index(t["label"]) < rank:
            index += 1
    current = [t["tab_id"] for t in tabs(workspace_id)]
    if tab_id in current and current.index(tab_id) == index:
        return True
    r = api("tab.move", {"tab_id": tab_id, "insert_index": index})
    return bool(r and not r.get("error"))


def ensure_layout(quiet=True):
    """First use of the skill in a workspace: the caller's tab becomes the coordinator tab.

    Returns a dict that describes the caller. Safe to call many times.
    """
    me = os.environ.get("HERDR_PANE_ID")
    ws = os.environ.get("HERDR_WORKSPACE_ID")
    if os.environ.get("HERDR_ENV") != "1" or not me or not ws:
        return {}
    code, data, raw = herdr("pane", "get", me)
    if not data or error_code(data):
        return {}
    pane = data["result"]["pane"]
    ws, tab_id, me = pane["workspace_id"], pane["tab_id"], pane["pane_id"]
    all_tabs = tabs(ws)
    my_tab = next((t for t in all_tabs if t["tab_id"] == tab_id), {})
    info = agent_info(me) or {}
    out = {"workspace_id": ws, "workspace": workspace_label(ws), "tab_id": tab_id,
           "tab": my_tab.get("label"), "pane_id": me, "name": info.get("name"), "claimed": False}
    record = read_record(me)
    if record:
        out["role"] = record.get("role")
        return out
    if my_tab.get("label") in ROLES:
        out["role"] = my_tab["label"]
    elif not any(t.get("label") == "coordinator" for t in all_tabs):
        herdr("tab", "rename", tab_id, "coordinator")
        place_role_tab(ws, tab_id, "coordinator")
        out.update(tab="coordinator", role="coordinator", claimed=True)
    else:
        return out
    if out.get("role") == "coordinator" and info and not info.get("name"):
        name = make_name(out["workspace"], "coordinator", live_agents())
        code, data, raw = herdr("agent", "rename", me, name)
        if code == 0 and not error_code(data):
            out["name"] = name
            herdr("pane", "rename", me, pane_label(name, info.get("agent")))
            write_record(me, {"pane_id": me, "name": name, "role": "coordinator", "harness": info.get("agent"),
                              "workspace_id": ws, "session": "primary", "self": True,
                              "created_at_epoch": time.time()})
    if out["claimed"] and not quiet:
        print(f"herdr: first use in workspace '{out['workspace']}'. Your tab is now 'coordinator' (tab 1). "
              f"Your name is {out.get('name')}.", file=sys.stderr)
    return out


# ---------------------------------------------------------------------------
# Catalog of tools, skills and processes. See resources.json.
# ---------------------------------------------------------------------------
MACHINE_CATALOG = os.environ.get("HERDR_SKILL_RESOURCES") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-skill", "resources.json")


def machine_file_data(machine_file=None):
    """Return the content of the machine file, or {} when it is absent or not valid."""
    path = MACHINE_CATALOG if machine_file is None else machine_file
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_catalog(machine_file=None):
    """Return the resources of the catalog, with the machine file on top."""
    path = os.path.join(SKILL_DIR, "resources.json")
    with open(path, encoding="utf-8") as f:
        resources = dict(json.load(f).get("resources", {}))
    extra = machine_file_data(machine_file).get("resources") or {}
    for source, entries in ((path, resources),
                            (MACHINE_CATALOG if machine_file is None else machine_file, extra)):
        for rid, entry in entries.items():
            if "roles" in entry and (not isinstance(entry["roles"], list) or any(
                    not isinstance(role, str) or role not in ROLES for role in entry["roles"])):
                print(f"error: {source}: resources.{rid}.roles must be a list of known role names: "
                      + ", ".join(ROLES), file=sys.stderr)
                sys.exit(2)
    for rid, entry in extra.items():
        if entry.get("remove"):
            resources.pop(rid, None)
        else:
            resources[rid] = entry
    return resources


def load_launch(cfg, machine_file=None):
    """Return the Pi executable override, if set. The machine file takes precedence."""
    launch = dict(cfg.get("launch") or {})
    launch.update(machine_file_data(machine_file).get("launch") or {})
    return {k: os.path.expanduser(v.replace("{skill}", SKILL_DIR))
            for k, v in launch.items() if k == "pi_executable" and isinstance(v, str) and v.strip()}


def mcp_servers(resources, group="web"):
    """Return MCP server settings for entries with a URL, in catalog order."""
    servers = {}
    for _, rid, e in sorted((e.get("order", 100), rid, e) for rid, e in resources.items()
                            if e.get("group") == group and e.get("kind") == "mcp"):
        name = e.get("mcp_server") or rid
        url = next((loc["url"] for loc in e.get("locations") or [] if loc.get("url")), None)
        if url and re.fullmatch(r"[A-Za-z0-9_-]+", name):
            settings = {"url": url}
            if "headers_helper" in e:
                settings["headers_helper"] = os.path.expanduser(e["headers_helper"])
            servers.setdefault(name, settings)
    return servers


def location_state(loc):
    """Return (text, found). found is True, False or None when there is no check."""
    if "file" in loc:
        path = os.path.expanduser(loc["file"])
        return loc["file"], os.path.isfile(path)
    if "url" in loc:
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(loc["url"], timeout=2):
                return loc["url"], True
        except urllib.error.HTTPError:
            return loc["url"], True  # the server answered
        except (OSError, ValueError):
            return loc["url"], False
    if "command" in loc:
        from shutil import which
        return loc["command"], which(loc["command"]) is not None
    return "", None


def resolve_resource(entry):
    """Find the first location that is present. Return (location text or None, found)."""
    locations = entry.get("locations") or []
    if not locations:
        return None, None
    for loc in locations:
        text, found = location_state(loc)
        if found:
            return text, True
    return None, False


def role_matches(entry, role):
    """Without a role filter, include even an entry with an empty roles list."""
    return role is None or "roles" not in entry or role in entry["roles"]


def catalog_lines(resources, group, role=None):
    """Return (lines for the role prompt, titles that are not on the machine)."""
    lines, absent = [], []
    chosen = sorted((e.get("order", 100), rid, e) for rid, e in resources.items()
                    if e.get("group") == group and role_matches(e, role))
    for _, rid, e in chosen:
        where, found = resolve_resource(e)
        if found is False:
            absent.append(e.get("title", rid))
            continue
        line = f"{len(lines) + 1}. **{e.get('title', rid)}** (`{rid}`). {e.get('use_when', '')} How: {e.get('load', '')}"
        if where and not where.startswith("http"):
            line += f" Location: `{where}`."
        lines.append(line)
    return lines, absent

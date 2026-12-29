#!/usr/bin/env python3
"""SessionStart and SessionEnd hook: tells herdr-core which Claude Code session runs in this terminal.

At a start, a resume, /clear and a compaction it writes the child record `desktop-chat` (OSC 7501) to the terminal
of Claude Code: app `claude-code`, title = the session ID, msg = the path of the session file. At the end of the
session it clears the record. A chat page finds the session by this record and checks it before it sends a text.
The state that Claude Code reports itself stays as it is.

It acts only in a terminal of herdr-core (HC_TERMINAL_ID), prints nothing and always exits 0. A subagent and a
`claude -p` or SDK run write nothing. Hooks run without a terminal, so the record goes to the terminal of the Claude
Code process: the first parent that is not a shell or Python. The read of the input, all `ps` calls and the wait for
the lock share one deadline of 2 s. One write that does not block carries the record; a full terminal drops it.

Order of the runs: a slow run of a start can end after a /clear, whose events are newer. So the runs of one terminal
take turns (a lock), and an order file per terminal keeps the start time of the last event that wrote. A run writes
nothing over the record of another event that started after it. The time never goes back. The order is that of the
starts of the runs: Claude Code gives a hook no time of its event. So the end of a session can start its run after the
start of the next session. When the order file names the start of another session, such an end writes no record: it
only adds the session that ended and its own start time to the order file. A slow start of that session, older than
this end, then clears the record, but only when no newer event has written: its session is over, and so is the one
before it.

The Herdr app can bring its own hook for the same record. Both can run for one event and then write the same record,
because they share the folder, the name, the lock and the format of the order file. Do not change these four here
alone: `herdr-chat-pane-<uid>/` in XDG_RUNTIME_DIR, else in the temp folder.

A run that cannot take its turn in time, or cannot use the order file, clears the record: it cannot tell whether an
older record is still right. The chat then sends nothing until the next event. An order file that cannot be read gets
the time of that clear. Standard library and `ps` only; Python 3.9 runs it.
"""
import base64
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # no file locks here: the hook writes nothing
    fcntl = None

# The clock of the order, the same for every process since the boot: CLOCK_MONOTONIC. On Linux it
# is the clock of time.monotonic(); on macOS that one starts at 0 in each Python 3.9 process.
_CLOCK = getattr(time, "CLOCK_MONOTONIC", None)


def clock():
    return time.clock_gettime(_CLOCK) if _CLOCK is not None else time.monotonic()


# The start of this run: its place in the order of the hook's events, taken before any slow step.
STARTED = clock()
# The boot of this computer as this run sees it: order times of another boot do not compare.
BOOT = time.time() - STARTED

RECORD = "desktop-chat"
APP = "claude-code"
CLEAR = "state=clear"
# An order note is about 130 bytes; a longer one is not of this hook.
NOTE_MAX = 1024
SESSION_ID_RE = re.compile(r"\A[A-Za-z0-9-]+\Z")
# The programs that can stand between Claude Code and this hook.
RUNNERS = {"sh", "bash", "dash", "zsh", "fish", "ksh", "ash", "python3", "python", "env"}
MAX_PARENTS = 8
# One deadline for the input, all `ps` calls and the turn of one run together.
DEADLINE_S = 2.0
END = STARTED + DEADLINE_S
# Order times whose boot differs by more than this are of another boot (or a clock change, a suspend).
BOOT_SLACK_S = 5.0


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def process(pid, timeout):
    """(tty, parent pid, program name) of `pid`, or None (also when `ps` takes longer than `timeout`)."""
    try:
        out = subprocess.run(["ps", "-o", "tty=,ppid=,comm=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=timeout).stdout.split(None, 2)
    except (OSError, subprocess.SubprocessError):
        return None
    if len(out) != 3 or not out[1].isdigit():
        return None
    return out[0], int(out[1]), os.path.basename(out[2].strip())


def agent_tty():
    """The terminal device of the Claude Code process that runs this hook, or None (also after the deadline)."""
    pid = os.getppid()
    for _ in range(MAX_PARENTS):
        left = END - clock()
        if pid <= 1 or left <= 0:
            return None
        info = process(pid, left)
        if info is None:
            return None
        tty, parent, name = info
        if name.lstrip("-") not in RUNNERS:
            # Claude Code itself: its terminal, or none.
            return None if tty in ("?", "??", "-", "") else "/dev/" + tty
        pid = parent
    return None


def record(data):
    """The fields of the record for this hook event, or None."""
    if data.get("agent_id"):
        return None  # a subagent's event
    event = data.get("hook_event_name")
    if event == "SessionEnd":
        return CLEAR
    sid, path = data.get("session_id"), data.get("transcript_path")
    if (event != "SessionStart" or not isinstance(sid, str) or not SESSION_ID_RE.fullmatch(sid)
            or not isinstance(path, str) or not os.path.isabs(path)):
        return None
    return f"state=idle:app={APP}:title={b64(sid)}:msg={b64(path)}"


def order_path(tty):
    """The order file of terminal `tty` in this user's private folder, or None."""
    base = os.environ.get("XDG_RUNTIME_DIR") or ""
    if not os.path.isabs(base) or not os.path.isdir(base):
        base = tempfile.gettempdir()
    folder = os.path.join(base, f"herdr-chat-pane-{os.getuid()}")
    try:
        os.mkdir(folder, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        return None  # not a private folder of this user
    return os.path.join(folder, re.sub(r"[^A-Za-z0-9]+", "-", tty).strip("-"))


def take_turn(path):
    """The open order file, locked for this run, or None (also after the deadline). Closing it ends the turn."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if clock() >= END:
                os.close(fd)
                return None
            time.sleep(0.01)


def read_note(fd):
    """The note of the last event that wrote: a dict, None for none yet (an empty file), or False
    when it cannot be read (not a note of this hook, or a torn one)."""
    raw = os.pread(fd, NOTE_MAX + 1, 0)
    if not raw:
        return None
    try:
        last = json.loads(raw) if len(raw) <= NOTE_MAX else None
    except ValueError:
        return False
    if (not isinstance(last, dict) or not isinstance(last.get("t"), (int, float))
            or not isinstance(last.get("boot"), (int, float))):
        return False
    return last


def same_boot(last):
    return abs(last["boot"] - BOOT) <= BOOT_SLACK_S


def newer_wrote(last, event, session):
    """True when the order note names another event (or session) that started after this run."""
    if not last or not same_boot(last):
        return False
    return last["t"] > STARTED and (last.get("event"), last.get("session")) != (event, session)


def ends_other(last, event, session):
    """True for the end of a session when the order note names the start of another session."""
    return bool(event == "SessionEnd" and last and same_boot(last)
                and last.get("event") == "SessionStart" and last.get("session") != session)


def held_end(last):
    """(session, start time) of the last end that `ends_other` held back; the time is -inf for none."""
    if last and same_boot(last) and isinstance(last.get("ended_t"), (int, float)):
        return last.get("ended"), last["ended_t"]
    return None, float("-inf")


def write_note(fd, note):
    """Replaces the order note; False when it was not written whole."""
    data = json.dumps(note).encode()
    os.ftruncate(fd, 0)
    return os.pwrite(fd, data, 0) == len(data)


def write_record(tty, fields):
    """One OSC 7501 write of `fields` to `tty`. It never raises: a failure writes nothing."""
    # Its own open file, non-blocking: Claude Code's own descriptors of the terminal keep their mode.
    try:
        fd = os.open(tty, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        if os.isatty(fd):
            data = f"\x1b]7501;id={RECORD}:{fields}\x1b\\".encode("ascii")
            # One write; a full terminal (EAGAIN) gets nothing. A part of it would leave the OSC
            # string open: one more try to end it, which may fail the same way.
            if 0 < os.write(fd, data) < len(data):
                os.write(fd, b"\x1b\\")
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def report(fd, tty, fields, event, session):
    """The step of a run in its turn (`fd`: the locked order file). True when it wrote its record
    or left the record of another event as it is; False when the order file cannot be read or written."""
    last = read_note(fd)
    if last is False:
        # The last event is unknown. A mark of now: every run that started before it (the one that
        # wrote the note too) writes nothing, and the next events report again.
        write_note(fd, {"t": clock(), "boot": BOOT, "event": None, "session": None})
        return False
    if newer_wrote(last, event, session):
        return True
    started = STARTED
    ended, ended_t = held_end(last)
    if ends_other(last, event, session):
        return ended_t >= started or write_note(fd, {**last, "ended": session, "ended_t": started})
    if event == "SessionStart" and session == ended and started < ended_t:
        # The late start of a session that has ended: report that end.
        fields, event, started = CLEAR, "SessionEnd", ended_t
    # The time never goes back: a run of the same event that started before the last one keeps
    # the later time, so an event that started between the two still writes nothing.
    at = max(started, last["t"]) if last and same_boot(last) else started
    note = {"t": at, "boot": BOOT, "event": event, "session": session}
    if ended_t > at:  # the start of that session can still come
        note.update(ended=ended, ended_t=ended_t)
    # The order first: a run that Claude Code ends after this still counts as this event.
    if not write_note(fd, note):
        return False
    write_record(tty, fields)
    return True


def read_input():
    """The hook input. It raises TimeoutError when the input does not end before the deadline."""
    def late(_signal, _frame):
        raise TimeoutError
    signal.signal(signal.SIGALRM, late)
    signal.setitimer(signal.ITIMER_REAL, max(0.001, END - clock()))
    try:
        return json.load(sys.stdin)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main():
    if not os.environ.get("HC_TERMINAL_ID") or fcntl is None:
        return
    # A `claude -p` or SDK run inherits HC_TERMINAL_ID of the terminal that starts it.
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk-"):
        return
    try:
        data = read_input()
    except (ValueError, TimeoutError):
        return
    fields = record(data) if isinstance(data, dict) else None
    tty = agent_tty() if fields else None
    if not tty:
        return
    try:
        path = order_path(tty)
        fd = take_turn(path) if path else None
    except Exception:
        fd = None
    if fd is None:
        # No turn: an older record must not stay (see the text at the top).
        write_record(tty, CLEAR)
        return
    try:
        done = report(fd, tty, fields, data.get("hook_event_name"), data.get("session_id"))
    except Exception:
        done = False
    try:
        if not done:
            write_record(tty, CLEAR)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never fail Claude Code's start or end
        pass
    sys.exit(0)

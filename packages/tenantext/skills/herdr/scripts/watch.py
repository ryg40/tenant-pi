#!/usr/bin/env python3
"""Wait until a result file exists and is not empty. The panel of Claude Code and the status line of agy name the wait.

Usage: watch.py --pane <pane-id> --file <path> [--timeout SECONDS] [--blocked]

The pane is the target that writes the file. The command writes the watch record of ask.py for it, checks the file
every 2 seconds, and removes the record at its end. It sends nothing. Without --blocked it reads no pane.

--blocked  also read the status of the pane every 10 seconds, each read bounded to 20 seconds. A pane that waits on a question or an approval ends the
           wait with exit 4 and the screen tail. This option selects the backend first (contract.json, `backend`).
           In a space with the auto-approval on (full edition only, when present), an agy permission card is no stop: the wait presses the
           key of option 1 (allow this call), checks that the card is gone, prints one line, logs the press and goes on.
           A card that stays after the second press ends the wait with exit 4 and one line that says so.

Exit codes: 0 the file is a regular file and not empty | 2 usage | 4 (--blocked) the pane waits on a question or an
approval that the auto-approval does not answer | 124 timed out (default --timeout 3600, 0 checks once; run it again)
"""
import os
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import (CONTRACT, agent_info, begin_watch, clip, core_get, core_screen, read_record,  # noqa: E402
                     require_backend, say_name, screen_tail)

POLL_SECONDS = 2
STATUS_SECONDS = 10  # --blocked: how often the status of the pane is read
READ_SECONDS = 20  # --blocked: the longest status or screen read; a stalled CLI cannot hold the wait
BLOCKED_EXIT = CONTRACT["ask"]["exit"]["blocked"]["code"]
BLOCKED_LINE = CONTRACT["ask"]["blocked_line_prefix"]


def answer(pane, backend):
    """The answer step of the agy auto-approval helper (full edition only). Without that module (an edition with no agy), every
    blocked pane stays blocked: ("blocked", None), as with the auto-approval off."""
    try:
        import auto_approve
    except ModuleNotFoundError as exc:
        if exc.name != "auto_approve":
            raise
        return "blocked", None
    return auto_approve.answer(pane, backend)


def usage():
    print(__doc__, file=sys.stderr)
    sys.exit(2)


def parse(argv):
    opts = {"pane": None, "file": None, "timeout": "3600", "blocked": False}
    i = 0
    while i < len(argv):
        key = argv[i][2:] if argv[i].startswith("--") else None
        if key == "blocked":
            opts["blocked"] = True
            i += 1
            continue
        if key not in opts or i + 1 >= len(argv):
            usage()
        opts[key] = argv[i + 1]
        i += 2
    if not opts["pane"] or not opts["file"]:
        usage()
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


def status_reader(pane):
    """(status, screen, backend) for the pane on the selected backend. A pane that is gone gives the status None."""
    found = require_backend("watch", core=True)
    if found["backend"] == "core":
        def status():
            state, terminal = core_get(pane)
            return ((terminal.get("status") or {}).get("state") if state == "ok" and terminal.get("state") == "live"
                    else None)
        return status, lambda: core_screen(pane, 40), "core"
    return (lambda: (agent_info(pane, timeout=READ_SECONDS) or {}).get("agent_status"),
            lambda: screen_tail(pane, 40, timeout=READ_SECONDS), found["backend"])


def main():
    opts = parse(sys.argv[1:])
    status, screen, backend = status_reader(opts["pane"]) if opts["blocked"] else (None, None, None)
    record = read_record(opts["pane"])
    name = record.get("name") if isinstance(record, dict) else None
    begin_watch(opts["pane"], say_name(name) or name, opts["timeout"])
    deadline = time.monotonic() + opts["timeout"]
    checked = None
    while not ready(opts["file"]):
        if status and (checked is None or time.monotonic() - checked >= STATUS_SECONDS):
            checked = time.monotonic()
            if status() == "blocked" and not ready(opts["file"]):
                outcome, line = answer(opts["pane"], backend)
                if line:
                    print(line, flush=True)
                if outcome != "blocked":
                    continue
                print(f"{BLOCKED_LINE} the pane {opts['pane']} waits on a question or an approval, and {opts['file']} "
                      "is not ready. Show this to the user; do not answer it yourself.")
                print("--- screen tail ---")
                print(clip(screen(), 3000))
                sys.exit(BLOCKED_EXIT)
        left = deadline - time.monotonic()
        if left <= 0:
            print(f"TIMED OUT: {opts['file']} is still absent or empty after {opts['timeout']} seconds.")
            sys.exit(124)
        time.sleep(min(POLL_SECONDS, left))
    print(f"ready: {opts['file']}")


if __name__ == "__main__":
    main()

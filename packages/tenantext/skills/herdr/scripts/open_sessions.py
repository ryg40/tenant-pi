#!/usr/bin/env python3
"""List the open agent sessions of this machine that loaded the kit before its last installation.

Usage: open_sessions.py

It reads the live terminals of the Herdr app (herdr-core) and changes nothing. One line for each old session: the
address, the name, the harness, what the session does now, the time of its last load, the time of the installation,
and what loads the new version.

It types into no session. herdr-core has no condition "only when the input is empty", and a message of another
program that waits for a typed command can come between that command and its Enter.

Last load: the start of the harness process, or a later reload that the transcript shows. Pi writes no row for a
`/reload`, so a Pi session that you reloaded by hand stays in the list until its next start. `/reload` also keeps the
old Pi version: after an update of Pi, quit the session and start it again (UPDATE.md).
Installation: the newest change of a file under packages/ of this kit, or the installation record of the harness.
Exit 0: the list is complete, also when it is empty. Exit 2: the sessions or the kit could not be read.
"""
import importlib
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import EDITION_HARNESSES, core_harness, core_terminals  # noqa: E402

KIT = os.path.realpath(os.path.join(os.path.dirname(os.path.realpath(__file__)), "../../../../.."))
STATES = {"idle": "free", "done": "free", "working": "works", "blocked": "waits for an answer"}
PI_STEP = "type /reload; after an update of Pi itself, quit Pi and start it again"
SKIP = {"test", "tests", "docs"}


def kit_time():
    """The newest change time of a tracked file under packages/ that a session can load, or None."""
    try:
        out = subprocess.run(["git", "-C", KIT, "ls-files", "-z", "--", "packages"], capture_output=True, text=True,
                             timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    times = []
    for name in out.stdout.split("\0") if out.returncode == 0 else []:
        if name and not SKIP & set(name.split("/")):
            try:
                times.append(os.lstat(os.path.join(KIT, name)).st_mtime)
            except OSError:
                pass  # a file that the working tree does not have
    return max(times, default=None)


def process_epoch(pid):
    """The start of the process as seconds since the epoch, or None. `ps` gives this form on Linux and macOS."""
    if type(pid) is not int or pid <= 1:
        return None
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10,
                             env=dict(os.environ, LC_ALL="C"))
        return time.mktime(time.strptime(out.stdout.strip(), "%a %b %d %H:%M:%S %Y"))
    except (OSError, ValueError, OverflowError, subprocess.TimeoutExpired):
        return None


def transcript(terminal):
    """The session file that the harness reports for its chat, or None."""
    chat = (terminal.get("records") or {}).get("desktop-chat")
    path = chat.get("msg") if isinstance(chat, dict) else None
    return path if isinstance(path, str) and path.endswith(".jsonl") and os.path.isabs(path) else None


def old_session(terminal, kit):
    """(loaded, installed, step) of a terminal with an old or unknown load, else None."""
    harness = core_harness(terminal)
    if harness not in EDITION_HARNESSES:
        return None
    pid = (terminal.get("foreground") or {}).get("pid") or terminal.get("pid")
    loaded, installed, step = process_epoch(pid), kit, PI_STEP
    if harness != "pi":
        module = importlib.import_module(f"harness_{harness}")
        step = module.RELOAD_STEP
        if hasattr(module, "load_times"):
            installed, reloaded = module.load_times(transcript(terminal))
            loaded = max((t for t in (loaded, reloaded) if t), default=None)
    if loaded and installed and loaded >= installed:
        return None
    return loaded, installed, step


def shown(epoch):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch)) if epoch else "unknown"


def main():
    if len(sys.argv) > 1:
        print(__doc__)
        return 0 if sys.argv[1:] in (["-h"], ["--help"]) else 2
    kit, terminals = kit_time(), core_terminals()
    if kit is None or terminals is None:
        print("error: could not read " + ("the files of the kit" if kit is None else "the herdr-core terminals"),
              file=sys.stderr)
        return 2
    print("PANE\tNAME\tHARNESS\tNOW\tLOADED\tINSTALLED\tTO LOAD THE NEW VERSION")
    for terminal in terminals:
        found = old_session(terminal, kit)
        if found:
            loaded, installed, step = found
            state = STATES.get((terminal.get("status") or {}).get("state"), "unknown")
            print("\t".join([terminal["address"], terminal.get("name") or "-", core_harness(terminal), state,
                             shown(loaded), shown(installed), step]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

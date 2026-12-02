#!/usr/bin/env python3
"""Wait until a result file exists and is not empty. The panel of Claude Code and the status line of agy name the wait.

Usage: watch.py --pane <pane-id> --file <path> [--timeout SECONDS]

The pane is the target that writes the file. The command writes the watch record of ask.py for it, checks the file
every 2 seconds, and removes the record at its end. It sends nothing and reads no pane.

Exit codes: 0 the file is a regular file and not empty | 2 usage | 124 timed out (default --timeout 3600, 0 checks
once; run it again)
"""
import os
import stat
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import begin_watch, read_record, say_name  # noqa: E402

POLL_SECONDS = 2


def usage():
    print(__doc__, file=sys.stderr)
    sys.exit(2)


def parse(argv):
    opts = {"pane": None, "file": None, "timeout": "3600"}
    i = 0
    while i < len(argv):
        key = argv[i][2:] if argv[i].startswith("--") else None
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


def main():
    opts = parse(sys.argv[1:])
    record = read_record(opts["pane"])
    name = record.get("name") if isinstance(record, dict) else None
    begin_watch(opts["pane"], say_name(name) or name, opts["timeout"])
    deadline = time.monotonic() + opts["timeout"]
    while not ready(opts["file"]):
        left = deadline - time.monotonic()
        if left <= 0:
            print(f"TIMED OUT: {opts['file']} is still absent or empty after {opts['timeout']} seconds.")
            sys.exit(124)
        time.sleep(min(POLL_SECONDS, left))
    print(f"ready: {opts['file']}")


if __name__ == "__main__":
    main()

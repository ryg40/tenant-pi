#!/usr/bin/env python3
"""The per-space owner switch that starts agy panes with no approval stop.

Usage: agy_skip.py on [--coordinators] --owner-word "<the words of the owner>" [--space ID] [--backend herdr1|core]
       agy_skip.py off [--coordinators] [--space ID] [--backend herdr1|core]
       agy_skip.py status [--space ID] [--backend herdr1|core]

on      turns agy skip-permissions on for the space of the calling pane, or for --space. --owner-word carries the
        words of the owner that asked for it: an agent never turns it on by itself (SKILL.md, the sources of an
        owner word). By default on and off affect only task roles (worker, reviewer, scout, researcher) without
        --interactive. Use --coordinators instead for coordinator starts, including handoffs. Both settings default
        to off. For the selected roles, spawn.py and herdr-role-set start new agy panes with --dangerously-skip-permissions and
        --settings '{"trustedWorkspaces":["<real cwd>"]}' (session-only, never saved). The state file keeps the
        words, the time, the backend and the space. The state stays on, also across coordinator handoffs, until `off`.
off     turns it off for the space. It needs no owner word.
status  prints both settings per space (task fields at top level, coordinator fields under coordinators) and a
        summary line; with --space, prints the one JSON line for that space.

--space defaults to the space of the calling pane: the label herdr.space on herdr-core, the workspace on Herdr 1.
--backend defaults to the backend of the calling pane (contract.json, `backend`).
State: <state folder of the skill>/agy-skip/spaces/[coordinators+]<backend>+<space>.json.
Exit codes: 0 done | 2 usage error, a missing owner word, or the backend refusal; nothing was changed
"""
import datetime
import json
import os
import re
import stat
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common  # noqa: E402
from _common import (CONTRACT, error_code, exit_codes, herdr, herdr_app_pane,  # noqa: E402
                     private_dir, require_backend, write_private)

RULES = CONTRACT["agy_skip"]
EXIT = exit_codes("agy_skip")
LINE = RULES["line_prefix"]
BACKENDS = CONTRACT["backend"]["names"]
READ_SECONDS = 20
SPACE_ID = re.compile(r"[^\s\x00-\x1f\x7f]{1,256}")


def usage(msg):
    print(f"error: {msg}", file=sys.stderr)
    print(__doc__, file=sys.stderr)
    sys.exit(EXIT["usage"])


def now_text():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# The state of each space.
# ---------------------------------------------------------------------------
def folder():
    return os.path.join(_common.STATE_DIR, "agy-skip")


def spaces_dir():
    return os.path.join(folder(), "spaces")


def state_path(backend, space, *, coordinators=False):
    prefix = "coordinators+" if coordinators else ""
    return os.path.join(spaces_dir(), f"{prefix}{backend}+{re.sub(r'[^A-Za-z0-9_.-]', '_', space)}.json")


def _read_json_file(path):
    """Read one regular, non-symlink JSON object file, else None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        with os.fdopen(fd, encoding="utf-8") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_state(backend, space, *, coordinators=False):
    """The state record of the space, or None. A record of another backend or space (a name clash) does not count."""
    data = _read_json_file(state_path(backend, space, coordinators=coordinators))
    if data is None or data.get("backend") != backend or data.get("space") != space:
        return None
    return data


def is_on(backend, space, *, coordinators=False):
    state = read_state(backend, space, coordinators=coordinators) if backend and space else None
    return bool(state and state.get("on") is True)


def write_state(backend, space, data, *, coordinators=False):
    path = state_path(backend, space, coordinators=coordinators)
    try:
        private_dir(folder())
        private_dir(spaces_dir())
        write_private(path, data)
    except (_common.LedgerError, OSError) as exc:
        usage(f"cannot write the state file {path}: {exc}")


# ---------------------------------------------------------------------------
# The commands.
# ---------------------------------------------------------------------------
def parse(argv, valued, *, allow_coordinators=False):
    opts, i = {}, 0
    while i < len(argv):
        key = argv[i][2:].replace("-", "_") if argv[i].startswith("--") else None
        if allow_coordinators and key == "coordinators":
            opts[key] = True
            i += 1
            continue
        if key not in valued or i + 1 >= len(argv) or argv[i + 1].startswith("--"):
            usage(f"unknown or incomplete argument {argv[i]!r}")
        opts[key] = argv[i + 1]
        i += 2
    return opts


def caller_space():
    """(backend, space) of the calling pane, or (backend, None)."""
    found = require_backend("agy_skip", core=True)
    if found["backend"] == "core":
        app = herdr_app_pane(found)
        return "core", ((app or {}).get("labels") or {}).get("herdr.space")
    pane = os.environ.get("HERDR_PANE_ID")
    if os.environ.get("HERDR_ENV") != "1" or not pane:
        return "herdr1", None
    code, data, raw = herdr("pane", "get", pane, timeout=READ_SECONDS)
    if code != 0 or not isinstance(data, dict) or error_code(data):
        return "herdr1", None
    return "herdr1", ((data.get("result") or {}).get("pane") or {}).get("workspace_id")


def target(opts):
    backend, space = opts.get("backend"), opts.get("space")
    if backend is not None and backend not in BACKENDS:
        usage(f"--backend must be one of {', '.join(BACKENDS)}")
    if space is not None and not SPACE_ID.fullmatch(space):
        usage("--space must be a space ID: 1 to 256 characters, no whitespace and no control character")
    if space is None or backend is None:
        found, mine = caller_space()
        backend = backend or found
        space = space or mine
        if space is None:
            usage("this process is in no Herdr pane with a space; give --space (and --backend)")
    return backend, space


def do_on(opts):
    word = (opts.get("owner_word") or "").strip()
    if not word:
        usage("on needs --owner-word with the words of the owner that asked for agy skip-permissions")
    backend, space = target(opts)
    set_state(backend, space, opts.get("coordinators", False), word)


def do_off(opts):
    backend, space = target(opts)
    set_state(backend, space, opts.get("coordinators", False), None)


def set_state(backend, space, coordinators, word):
    enabled = word is not None
    if not enabled:
        old = read_state(backend, space, coordinators=coordinators) or {}
        word = old.get("owner_word")
    write_state(backend, space, {"on": enabled, "backend": backend, "space": space,
                                 "owner_word": word, "time": now_text()}, coordinators=coordinators)
    scope = "coordinator" if coordinators else "task"
    print(f"{LINE} {'on' if enabled else 'off'} for new agy {scope} panes in space {space} ({backend}). "
          f"State: {state_path(backend, space, coordinators=coordinators)}")


def fields(data):
    data = data or {}
    return {"state": "on" if data.get("on") is True else "off",
            "owner_word": data.get("owner_word"), "time": data.get("time")}


def status_row(backend, space):
    return {"backend": backend, "space": space, **fields(read_state(backend, space)),
            "coordinators": fields(read_state(backend, space, coordinators=True))}


def do_status(opts):
    if opts.get("space") is not None:
        backend, space = target(opts)
        print(json.dumps(status_row(backend, space)))
        return
    only_backend = opts.get("backend")
    if only_backend is not None and only_backend not in BACKENDS:
        usage(f"--backend must be one of {', '.join(BACKENDS)}")
    directory = spaces_dir()
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        names = []
    seen = set()
    on_count = coordinator_count = 0
    for name in names:
        if not name.endswith(".json"):
            continue
        data = _read_json_file(os.path.join(directory, name))
        if data is None:
            continue
        backend, space = data.get("backend"), data.get("space")
        if only_backend is not None and backend != only_backend:
            continue
        if backend not in BACKENDS or not isinstance(space, str) or (backend, space) in seen:
            continue
        seen.add((backend, space))
        row = status_row(backend, space)
        on_count += row["state"] == "on"
        coordinator_count += row["coordinators"]["state"] == "on"
        print(json.dumps(row))
    print(json.dumps({"spaces": len(seen), "on": on_count, "coordinators_on": coordinator_count,
                      "state_dir": directory}))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        usage("give on, off or status")
    command, rest = argv[0], argv[1:]
    commands = {"on": (do_on, ("owner_word", "space", "backend")),
                "off": (do_off, ("space", "backend")),
                "status": (do_status, ("space", "backend"))}
    if command not in commands:
        usage(f"unknown command {command!r}")
    run, valued = commands[command]
    if command != "status":
        _common.require_handoff_ready(require_backend("agy_skip", core=True), "agy_skip")
    run(parse(rest, valued, allow_coordinators=command != "status"))


if __name__ == "__main__":
    main()

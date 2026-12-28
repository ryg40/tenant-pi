#!/usr/bin/env python3
"""Move one agent session from a Herdr 1 pane into a terminal of herdr-core.

Usage: move.py <pane> [--space <name>] [--go]

Without --go it prints the plan and changes nothing. With --go it ends the agent process in the old pane and starts the
same session in herdr-core: same session ID, model, thinking level, account, permission mode, role prompt and folder.

<pane>    the ID of the Herdr 1 pane, for example w1H:p4, or the name of its agent. Not the pane that runs this script.
--space   the name or the ID of the herdr-core space. Default: the name of the Herdr 1 workspace. A space with that name
          is used; without one, move.py makes a new space.

It refuses, and changes nothing, when: the agent is not idle or done; its input box holds text or cannot be read
without doubt (a suggestion counts as text); the folder of the session is gone; no session ID or no valid session file
is there; the agent process is not clear; the pane record belongs to an earlier agent; a handoff of the pane is
pending; more than one space has the name; the session is a coordinator and the space has one already; or the start
command of Pi had arguments that move.py does not know.

Background jobs of the agent end with its process. The plan names them, and gives a command for each open wait.

The model and the level are those that the session file shows last; a `note:` line says what it does not show.
Pi hides its start command, so its other arguments come from the pane record of the kit.
move.py does not move an agy session (SPAWN.md, section 3c).

Exit codes: 0 plan printed, or the session moved | 1 the old process ended and no new terminal runs: the output gives the
command that resumes the session | 2 refused, nothing was changed | 3 the old process did not end in 20 s, no new
terminal was started | 4 a new terminal runs, but it did not show the session yet: read it before you do anything else |
5 the old process ended, and it is not known whether a new terminal runs: check `hc ls` first | 6 the session runs in the
new terminal, but its pane record is missing: the output says how to finish, or what could not be read
"""
import contextlib
import importlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common  # noqa: E402
import handoff  # noqa: E402
import spawn  # noqa: E402
from _common import (COORDINATOR_LABEL, EDITION_HARNESSES, LedgerError, agent_info, core_coordinator_record,  # noqa: E402
                     core_error_kind, core_get, core_local, core_project, core_role_tab, core_terminals, exit_codes, hc, herdr,
                     is_input_rule, ledger_dir, locked_file, pane_label, pane_shown, read_record, record_path, remove_record,
                     require_backend, require_handoff_ready, say_name)
from init import name_role, other_coordinator  # noqa: E402
from role_set import input_area  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
EXIT = exit_codes("move")
END_SECONDS = 20  # the wait for the end of the old process
START_SECONDS = 90  # the wait for the session in the new terminal
LOCK_SECONDS = 30
LOOK_SECONDS = 10  # the search for a terminal after `hc run` gave no clear answer
EMPTY_INPUT = {"claude": "❯", "pi": ""}
# A border of a Pi input box with rows out of view, at each width: `─── ↑ 3 more ──`, and cut off as `─── ↑ 3...`.
SCROLL_BORDER = re.compile(r"^\s*─+ ?(?:[↑↓]|\.\.\.)", re.M)
# What stays the same while the command runs: a later look at the pane can find another agent.
SAME_AGENT = ("pane_id", "pid", "start", "sid", "harness")
# The errors of `hc run` that prove that it started nothing (hc 0.1.22, checked against a core of its own). `spawn_failed`
# is not one: it also stands for a program that starts late. `unavailable` stands for a core that restarted meanwhile.
RUN_REFUSALS = ("usage", "invalid_params", "name_taken")
# The fields of the old pane record that belong to the old pane or to a handoff of it.
OLD_PANE_FIELDS = ("handoff_attempt", "handoff_committed", "launcher", "owner_pane_id", "pi_session", "meta_recorded")


def refuse(why):
    print(f"move.py: refused: {why}. Nothing was changed.", file=sys.stderr)
    sys.exit(EXIT["refused"])


@contextlib.contextmanager
def checks():
    """The checks before the end of the old process: a refusal of spawn.py has exit codes of its own, here it is 2. A check
    that breaks is a refusal too."""
    try:
        yield
    except SystemExit as exc:
        sys.exit(EXIT["refused"] if exc.code else 0)
    except Exception as exc:
        refuse(f"a check failed ({type(exc).__name__}: {exc})")


def parse(argv):
    opts, words = {"pane": None, "space": None, "go": False}, list(argv)
    while words:
        word = words.pop(0)
        if word == "--go":
            opts["go"] = True
        elif word == "--space" and words and words[0].strip():
            opts["space"] = words.pop(0).strip()
        elif not word.startswith("-") and opts["pane"] is None:
            opts["pane"] = word
        else:
            print(_common.edition_doc(__doc__) or "", file=sys.stderr)
            sys.exit(EXIT["refused"])
    if not opts["pane"]:
        print(_common.edition_doc(__doc__) or "", file=sys.stderr)
        sys.exit(EXIT["refused"])
    return opts


# ---------------------------------------------------------------------------
# The old pane
# ---------------------------------------------------------------------------
def rule_shape(line):
    """(indent, width in cells) of a rule. Both borders of an input box have the same."""
    text = line.strip()
    return len(line) - len(line.lstrip()), sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def box_problem(screen, harness):
    """Why the input box on `screen` does not count as empty, or None. input_area takes the last two rules as the box and
    drops each box-drawing character, so a draft that holds such characters can look empty to it."""
    area, hidden = input_area(screen)
    if area is None or harness == "claude" and _common.panel_in(screen):
        return "cannot be read, or a panel is open in front of it"
    if SCROLL_BORDER.search(screen):
        return "has rows out of view, or a line of the conversation looks like that. Send or delete a long draft first"
    lines = screen.rstrip("\n").split("\n")
    rules = [i for i, line in enumerate(lines) if is_input_rule(line)]
    top, bottom = rules[-2:]
    if hidden or "\n".join(lines[top + 1:bottom]).strip() != EMPTY_INPUT[harness]:
        return "holds text (a suggestion counts too). Send it or delete it first"
    tops = [i for i in rules[:-1] if rule_shape(lines[i]) == rule_shape(lines[bottom])
            and (harness != "claude" or lines[i + 1].lstrip().startswith(EMPTY_INPUT["claude"]))]
    if tops != [top]:
        return ("cannot be told from a draft that holds a line of ─. Look at the pane and delete such a draft. When the line "
                "belongs to a reply, another width does not help, because it is drawn again. Ask the agent for the numbers 1 to "
                "80, one on each line: that moves the line out of view")
    return None


def above_box(screen):
    """The part of the screen above the input box: the conversation, without the box and the footer."""
    lines = screen.rstrip("\n").split("\n")
    return lines[:[i for i, line in enumerate(lines) if is_input_rule(line)][-2]]


def free_agent(target):
    """The agent record of the pane with its `screen`, when the agent is idle or done and its input box is empty, or a
    refusal. The screen is read last: text can be typed at any time."""
    info = agent_info(target)
    if not info:
        refuse(f"Herdr 1 shows no agent for {target}")
    pane = info["pane_id"]
    harness = _common.CORE_APP_HARNESS.get(info.get("agent"), info.get("agent"))
    if harness not in EDITION_HARNESSES or harness not in EMPTY_INPUT:
        refuse(f"move.py cannot move a session of {harness or 'an unknown program'} (SPAWN.md, section 3c)")
    if info.get("agent_status") not in ("idle", "done"):
        refuse(f"the agent of {pane} is {info.get('agent_status') or 'in an unknown state'}, not idle or done")
    code, _, screen = herdr("agent", "read", pane, "--source", "visible")
    problem = box_problem(screen, harness) if code == 0 else "cannot be read"
    if problem:
        refuse(f"the input box of {pane} {problem}")
    mode = importlib.import_module("harness_claude").screen_mode(screen) if harness == "claude" else None
    return dict(info, harness=harness, sid=(info.get("agent_session") or {}).get("value"), screen=screen, mode=mode)


def other_config(pid):
    """The CLAUDE_CONFIG_DIR of the process when its sessions are not those that the kit reads, else None."""
    entries = (handoff.mac_environ if sys.platform == "darwin" else handoff.linux_environ)(pid)
    if entries is None:
        refuse(f"the environment of process {pid} cannot be read")
    folder = dict(entry.split("=", 1) for entry in entries if "=" in entry).get("CLAUDE_CONFIG_DIR")
    same = all(os.path.realpath(os.path.join(folder, name)) == os.path.realpath(os.path.expanduser(f"~/.claude/{name}"))
               for name in ("projects", "sessions")) if folder else True
    return None if same else folder


def settled_agent(target):
    """free_agent with `pid`, `start`, `shell`, `file` and `stamp` (the state of the session file), or a refusal."""
    info = free_agent(target)
    pane, harness = info["pane_id"], info["harness"]
    shell = _common.herdr1_processes(pane)[0].get("shell_pid")
    if not shell:
        refuse(f"the processes of {pane} cannot be read")
    if _common.descends_from(shell):
        refuse(f"{pane} is the pane that runs this script. Run it from another pane")
    info = dict(_common.with_agent_pid(info), shell=shell)
    if not info["pid"]:
        refuse(f"{pane} has no single running {harness} process")
    if not info["sid"]:
        refuse(f"Herdr 1 gives no session ID for {pane}")
    if harness == "claude" and (folder := other_config(info["pid"])):
        refuse(f"the session runs with CLAUDE_CONFIG_DIR={folder}, and move.py can read only the sessions of ~/.claude")
    if harness == "claude" and _common.claude_core_session(info["pid"]) not in (None, info["sid"]):
        refuse(f"Herdr 1 and Claude Code name different sessions for {pane}")
    info["file"] = _common.session_file(info)
    if not info["file"]:
        refuse(f"the session {info['sid']} has no file on disk, so nothing can resume it (a session with no message has none)")
    found = os.stat(info["file"])
    info["stamp"] = (found.st_ino, found.st_size, found.st_mtime_ns)
    return info


def session_rows(info):
    """The entries of the session file. A refusal when they cannot be read or no session can be resumed from them."""
    rows = _common.transcript_rows(info["file"])
    if rows is None:
        refuse(f"the session file {info['file']} cannot be read")
    rows = [row for row in rows if row]
    if info["harness"] == "pi":
        # Pi starts a new session for a file without this header, also when the command names the file.
        header = _common._header(info["file"])
        valid = header and isinstance(header.get("id"), str) and header["id"].strip()
    else:
        valid = any(row.get("type") in ("user", "assistant") for row in rows)
    if not valid:
        refuse(f"the session file {info['file']} holds no valid session, so nothing can resume it")
    return rows


def old_record(info):
    """The pane record of the live agent, {} without one, or a refusal."""
    pane = info["pane_id"]
    record = read_record(pane)
    if record is None and os.path.lexists(record_path(pane)) or not isinstance(record or {}, dict):
        refuse(f"the pane record {record_path(pane)} cannot be read")
    record = record or {}
    for key, live in (("name", info.get("name")), ("harness", info["harness"]), ("workspace_id", info["workspace_id"])):
        if record.get(key) and record[key] != live:
            refuse(f"the pane record of {pane} names {key} {record[key]}, but the agent there has {live or 'none'}. The record "
                   "belongs to an earlier agent of the pane. If it is the same agent and only its name is gone, give it the "
                   "name again with `herdr agent rename`")
    if os.path.lexists(_common.retired_path(pane)):
        refuse(f"{pane} is a retired coordinator")
    if record.get("handoff_attempt") and _common.handoff_status(pane, record, False) != "authorized":
        refuse(f"a handoff of {pane} is pending or not verified")
    return record


def last_check(plan):
    """The last step before the signal: refuse when anything differs from the plan. The two reads of Herdr 1 come last, the
    status and then the screen, and no slow call follows them."""
    old = plan["info"]
    now = settled_agent(old["pane_id"])
    if old_record(now) != plan["record"]:
        refuse("the pane record changed during the checks")
    last = free_agent(old["pane_id"])
    if (any(now[key] != old[key] for key in (*SAME_AGENT, "file", "stamp"))
            or any(last.get(key) != old.get(key) for key in ("sid", "harness", "name", "workspace_id", "mode"))
            or above_box(last["screen"]) != above_box(now["screen"])):
        refuse("the agent of the pane changed during the checks. Try again when it is idle")


def process_facts(info):
    """(arguments, kept variables, folders) of the agent process at its start."""
    pid = info["pid"]
    if sys.platform == "darwin":
        launch, entries, cwd = handoff.mac_launch(pid), handoff.mac_environ(pid), info.get("foreground_cwd")
    else:
        launch, entries = handoff.linux_launch(pid), handoff.linux_environ(pid)
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = None
    if not launch or entries is None or not cwd or not os.path.isdir(cwd):
        refuse(f"the command, the environment or the folder of process {pid} cannot be read")
    env = dict(entry.split("=", 1) for entry in entries if "=" in entry)
    return list(launch[1]), env, [cwd, info.get("cwd"), info.get("foreground_cwd")]


def option(args, *names):
    """The last value of an option in `args`, or None."""
    value = None
    for i, arg in enumerate(args):
        key, equals, given = arg.partition("=")
        if key in names:
            value = given if equals else (args[i + 1] if i + 1 < len(args) else None)
    return value


def with_option(args, name, value):
    """`args` of a resume command with one `name value`, directly after the session."""
    rest, words = [], list(args[2:])
    while words:
        word = words.pop(0)
        if word == name:
            del words[:1]
        elif not word.startswith(name + "="):
            rest.append(word)
    return [*args[:2], name, value, *rest]


def claude_settings(module, args, rows, shown):
    """(arguments, notes): the model and the level that the transcript shows last, in place of those of the start command,
    and the permission mode `shown` on the screen. Without it, the mode counts only when the start command and the transcript
    name the same one, else the session gets `manual`: Shift+Tab leaves no row, so a wider mode would be a guess."""
    now, notes = module.last_settings(rows), []
    given, last = option(args, "--model"), now["model"]
    if last and not module.same_model(given, last):
        if given and module.full_model(given):
            args = with_option(args, "--model", last)
            notes.append(f"the start command names the model {given}, the last reply came from {last}: the new command names "
                         f"{last}. The transcript does not show a 1M context ([1m]): check /model")
        else:
            notes.append(f"the last reply came from the model {last}, and the start command names {given or 'no model'}. The new "
                         "command leaves that as it is: check /model")
    level = now["level"]
    if level in module.LEVELS:
        if level != option(args, "--effort"):
            args = with_option(args, "--effort", level)
    else:
        notes.append("the transcript does not show the level, so it is that of the start command: check /effort")
    if now["later"]:
        notes.append(f"{' and '.join(now['later'])} came after the last reply, so the new command does not hold that choice: "
                     "set it again")
    skip = "--dangerously-skip-permissions"
    start = "bypassPermissions" if skip in args else option(args, "--permission-mode")
    mode = shown
    if not mode:
        # `default` is the older name of `manual`.
        named = ["manual" if name == "default" else name for name in (start, now["mode"])]
        mode = named[0] if named[0] == named[1] and named[0] in module.MODES else "manual"
        notes.append(f"the screen does not show the permission mode. The start command names {start or 'none'} and the "
                     f"transcript {now['mode'] or 'none'}, so the new session gets {mode}: check it")
    if mode != start:
        # The skip option wins over --permission-mode. The other form only allows the mode.
        args = ["--allow-dangerously-skip-permissions" if arg == skip else arg for arg in args]
        args = with_option(args, "--permission-mode", mode)
    return args, notes


def claude_launch(info, record):
    module = importlib.import_module("harness_claude")
    argv, env, folders = process_facts(info)
    try:
        args, message = module.resume_args(argv[1:], info["sid"])
    except ValueError as exc:
        refuse(f"the start command has the option {exc}, which move.py does not know, so it cannot copy the command")
    args, notes = claude_settings(module, args, session_rows(info), info["mode"])
    # Claude Code finds a session only from the folder that holds it.
    stored = os.path.basename(os.path.dirname(info["file"]))
    cwd = next((f for f in folders if f and os.path.isdir(f) and module.project_folder(f)[:200] == stored[:200]), None)
    if not cwd:
        refuse(f"the session belongs to another folder than the agent now has (projects/{stored})")
    kept = {k: env[k] for k in spawn.SESSION_VARIABLES if k in env}
    account = env.get("CLAUDE_ACCOUNT_SLOT") or None
    if account:
        if account not in spawn.ACCOUNTS:
            refuse(f"the account {account!r} of the process is not known")
        spawn.check_account_program(account)
    elif env.get("CLAUDE_CONFIG_DIR"):
        kept["CLAUDE_CONFIG_DIR"] = env["CLAUDE_CONFIG_DIR"]
    if message:
        notes.append("the first message of the start command is left out: the session holds it")
    skip = "--dangerously-skip-permissions" in args
    return {"program": f"claude{account}" if account else "claude", "args": args, "env": kept, "cwd": cwd, "account": account,
            "model": option(args, "--model"), "thinking": option(args, "--effort"),
            "mode": "bypassPermissions" if skip else option(args, "--permission-mode"), "notes": notes}


def pi_session_model(rows):
    """(model, level) that the Pi session uses now, each None when its branch does not name it. As the session manager of
    Pi: the branch is the last entry with its parents, and the model of a reply counts like a change of the model."""
    model = level = None
    rows = [row for row in rows if row.get("type") != "session"]
    if all(row.get("id") for row in rows):  # else a file of the first version, which has no branches
        index = {row["id"]: row for row in rows}
        branch, row = [], rows[-1] if rows else None
        while row:
            branch.append(row)
            row = index.pop(row.get("parentId"), None)  # pop: a loop in the file ends the walk
        rows = branch[::-1]
    for row in rows:
        reply = row.get("message") if row.get("type") == "message" else None
        if row.get("type") == "model_change" and row.get("provider") and row.get("modelId"):
            model = f"{row['provider']}/{row['modelId']}"
        elif isinstance(reply, dict) and reply.get("role") == "assistant" and reply.get("provider") and reply.get("model"):
            model = f"{reply['provider']}/{reply['model']}"
        elif row.get("type") == "thinking_level_change" and row.get("thinkingLevel"):
            level = row["thinkingLevel"]
    return model, level


def pi_starts(env, launcher, text):
    """The lengths that `node <path of pi>` can have in the process with `env`, or None when its path cannot be told.
    `text` is that of the `launcher`."""
    kit = re.findall(r'^exec (.+) "\$@"$', text, re.M) if "\n# tenant-pi runtime: " in text else None
    paths = {os.path.join(folder, "pi") for folder in env.get("PATH", "").split(":") if folder}
    if kit:  # the last line of the launcher names the path; the PATH shows that it was the same at the start
        paths &= set(shlex.split(kit[-1]))
    else:
        paths = {path for path in {*paths, launcher} if _common.PI_CLI.search(os.path.realpath(path))}
    if len(paths) != 1:
        return None
    size = len(b"node") + 1 + len(os.fsencode(paths.pop())) + 1
    # In a terminal of herdr-core the launcher adds this option itself, and will do so again.
    chat = "/mods/chat-pane/pi-session.js"
    added = (env.get("HERDR_APP_HOME") or env.get("HOME", "") + "/.config/herdr-app") + chat
    own = env.get("HC_TERMINAL_ID") and chat in text and os.path.isfile(added)
    return {size, size + len(b"--extension") + 1 + len(os.fsencode(added)) + 1} if own else {size}


def hidden_arguments(pid, starts, args):
    """True when the start command of the Pi process had another length than `args`, None when that cannot be told.
    `starts` is the answer of pi_starts.

    Pi writes its title over its command line, but Linux keeps the length of the old one: `node <path of pi> <args>`."""
    if sys.platform == "darwin" or not starts:
        return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            size = len(f.read())
    except OSError:
        return None
    return size - sum(len(os.fsencode(arg)) + 1 for arg in args) not in starts


def pi_launch(info, record):
    _, env, folders = process_facts(info)
    known = record.get("harness") == "pi" and record.get("access")  # spawn.py wrote the record
    old = spawn.native_args(record, None, False, record["name"], False, resources=[]) if known else []
    model, level = pi_session_model(session_rows(info))
    model, level = model or record.get("model"), level or record.get("thinking")
    new = spawn.native_args(dict(record, model=model, thinking=level), None, False, record["name"], False,
                            resources=[]) if known else []
    executable = record.get("executable") or spawn.pi_executable()
    launcher = shutil.which(executable)
    if not launcher:
        refuse(f"the Pi launcher {executable} does not exist")
    with open(launcher, encoding="utf-8", errors="replace") as f:
        text = f.read(65536)
    notes = []
    # The second form is a session that somebody resumed by hand.
    starts = pi_starts(env, launcher, text)
    hidden = [hidden_arguments(info["pid"], starts, args) for args in (old, ["--session", info["file"], *old])]
    if None in hidden:
        notes.append("Pi hides its start command, and move.py cannot prove that these are all its arguments. Compare the "
                     "new command with the command that started the pane")
    kept = {k: env[k] for k in spawn.SESSION_VARIABLES if k in env}
    profile = env.get("PI_CODING_AGENT_DIR")
    if profile:
        sets = re.findall(r"^export PI_CODING_AGENT_DIR=(.+)$", text, re.M)
        if not sets:
            kept["PI_CODING_AGENT_DIR"] = profile
        elif shlex.split(sets[-1])[:1] != [profile]:
            refuse(f"the session uses the Pi profile {profile}, and {launcher} starts another one")
    return {"program": executable, "args": ["--session", info["file"], *new], "env": kept,
            "cwd": _common._header_cwd(info["file"]) or folders[0], "account": record.get("account"), "model": model,
            "thinking": level, "mode": None, "notes": notes, "unknown_arguments": all(hidden)}


def old_role(info, record):
    """The role of the pane: its record, its name, else the label of its role tab. None for a plain session."""
    role = record.get("role") or name_role(info.get("name"))
    if not role:
        label = next((t.get("label") for t in _common.tabs(info["workspace_id"]) if t["tab_id"] == info["tab_id"]), None)
        role = label if label in _common.ROLES else None
    return role


# ---------------------------------------------------------------------------
# What ends with the process
# ---------------------------------------------------------------------------
def below(pid):
    """{pid: (parent, argv, folder or None)} of each process below `pid`, parents first. ValueError when the list cannot be
    read."""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=10, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(str(exc)) from exc
    kids = {}
    for line in out.splitlines():
        child, parent = map(int, line.split())
        kids.setdefault(parent, []).append(child)
    launch = handoff.mac_launch if sys.platform == "darwin" else handoff.linux_launch
    found, todo = {}, [pid]
    while todo:
        parent = todo.pop(0)
        for child in kids.get(parent, []):
            if child not in found:
                try:
                    cwd = os.readlink(f"/proc/{child}/cwd")
                except OSError:  # it ended, or macOS
                    cwd = None
                found[child] = (parent, list((launch(child) or ("", ()))[1]), cwd)
                todo.append(child)
    return found


def skill_script(argv, cwd):
    """(script, its arguments) when `argv` is Python with watch.py, delegate.py or ask.py of a herdr skill, else None. The
    folder of the script must be `scripts`; a relative path without a known `cwd` counts by its name."""
    for i, word in enumerate(argv[1:], 1):
        if word.startswith("-"):
            continue
        folder, name = os.path.split(os.path.normpath(os.path.join(cwd or "", word)))
        if (os.path.basename(argv[0]).lower().startswith("python") and name in ("watch.py", "delegate.py", "ask.py")
                and (os.path.basename(folder) == "scripts" or not cwd and not os.path.isabs(word))):
            return name, argv[i + 1:]
        return None
    return None


def open_waits(processes):
    """The open waits of the old session: dicts with `pane`, `file`, `timeout`, `blocked` (it reports a question of the
    worker) and `sent` (the task was delivered). `pane` None: a delegate.py that had not named its pane yet."""
    scripts = {pid: found for pid, (_, argv, cwd) in processes.items() if (found := skill_script(argv, cwd))}
    waits = []
    for pid, (name, args) in scripts.items():
        parent, inner = processes[pid][0], False
        while parent in processes:  # the step of a delegate.py: that one gives the wait
            inner = inner or parent in scripts
            parent = processes[parent][0]
        if inner:
            continue
        wait = {"pane": option(args, "--pane"), "file": option(args, "--file"), "timeout": option(args, "--timeout"),
                "blocked": "--blocked" in args, "sent": False}
        if name == "ask.py":
            wait.update(pane=args[0] if args else None, file=None)
        elif name == "delegate.py":
            wait.update(file=option(args, "--result"), blocked=True)
            for child, (step, words) in scripts.items():
                if processes[child][0] == pid:
                    wait["pane"] = option(words, "--pane") if step == "watch.py" else words[0] if words else None
                    wait["sent"] = step == "watch.py"  # delegate.py starts it only after the send
        if wait["file"]:
            wait["file"] = os.path.join(processes[pid][2] or "", wait["file"])
        waits.append(wait)
    return waits


def wait_lines(waits):
    if not waits:
        return ["open waits of the old session: none found"]
    lines = ["open waits of the old session. Start each one again in the new terminal, as a background command:"]
    # The new terminal is on herdr-core. Without HC_TERMINAL_ID, the scripts read a pane of Herdr 1.
    server = [f"{k}={os.environ[k]}" for k in ("HERDR_SESSION", "HERDR_SOCKET_PATH") if os.environ.get(k)]
    herdr1 = ["env", "-u", "HC_TERMINAL_ID", "HERDR_ENV=1", *server, "python3"]
    for wait in waits:
        limit = ["--timeout", wait["timeout"]] if wait["timeout"] else []
        if not wait["pane"]:
            lines.append(f"  A delegate.py was still starting its pane (result file {wait['file']}). It ended with the old "
                         "process. Look for that pane with `herdr agent list`, and read there whether it got the task.")
            continue
        if wait["file"]:
            blocked = ["--blocked"] if wait["blocked"] else []
            command = [*(herdr1 if blocked else ["python3"]), os.path.join(HERE, "watch.py"), "--pane", wait["pane"], "--file",
                       wait["file"], *limit, *blocked]
        else:
            command = [*herdr1, os.path.join(HERE, "ask.py"), wait["pane"], "--wait-only", *limit]
        lines.append("  " + shlex.join(command))
        lines.append("    The task was delivered. Never send it again." if wait["sent"] else
                     "    It is not proven that the task was delivered. Read the pane first. Send the task only when the pane "
                     "never got it.")
        if wait["file"] and not wait["blocked"]:
            lines.append("    This wait does not report a question of the worker, like the original.")
    return lines


def ending(info, processes):
    """What ends with the agent process, as one line. The names hold no arguments: those can hold a secret."""
    coverage, jobs, why = handoff.scan_jobs((info["pid"], int(info["start"]) if info["start"].isdigit() else 0),
                                            info["shell"], info["harness"])
    if coverage not in ("jobs_found", "no_jobs"):
        return f"the agent process and all work inside it; its background jobs cannot be listed ({why})"
    pids = {job["pid"] for job in jobs}
    named = [f"{job['command']} (PID {job['pid']})" for job in jobs if processes.get(job["pid"], (None,))[0] not in pids]
    line = "the agent process" + (", and its background jobs: " + "; ".join(named) if named else "; no background job found")
    return line + ". Work inside the agent process (subagents, timers) ends too and cannot be seen here"


# ---------------------------------------------------------------------------
# The new terminal
# ---------------------------------------------------------------------------
def find_space(name):
    """(space ID, live terminals of the space) for a name or an ID; (None, []) when none has it."""
    terminals = core_terminals()
    if terminals is None:
        refuse("the terminals of herdr-core cannot be listed")
    spaces = {}
    for terminal in terminals:
        spaces.setdefault(terminal["labels"]["herdr.space"], []).append(terminal)
    if name in spaces:
        return name, spaces[name]
    ids = [space for space, rows in spaces.items() if name in {core_project(row) for row in rows}]
    if len(ids) > 1:
        refuse(f"{len(ids)} spaces have the name {name}. Choose one with --space <ID>: "
               + ", ".join(f"{space} (holds {spaces[space][0]['address']})" for space in ids))
    return (ids[0], spaces[ids[0]]) if ids else (None, [])


def check_coordinator(plan, terminals):
    other = other_coordinator(terminals, None) if plan["role"] == "coordinator" else None
    if other:
        who = pane_shown(other["address"], other.get("name"), (other.get("labels") or {}).get("where"))
        refuse(f"{who} is the coordinator of the space {plan['space_name']}. Hand off or end that terminal first, or name "
               "another space with --space")


def new_labels(plan, terminals):
    role, space = plan["role"], plan["space"]
    tab = "tb" + uuid.uuid4().hex
    if role == "coordinator":
        # The tab of the coordinator, when the space still shows one, else a new tab.
        tab = next((t["labels"]["herdr.tab"] for t in terminals if t["labels"].get("herdr.tab")
                    and (t["labels"].get("herdr.tab.name") == role
                         or str(t["labels"].get("where")).endswith(f" / {role}"))), tab)
    elif role:
        tab = core_role_tab({"herdr.space": space}, role)
    labels = {"herdr.space": space, "herdr.tab": tab, "herdr.tab.name": role or "session", "herdr.seen": "0",
              "where": f"{plan['space_name']} / {role or 'session'}"}
    if role:
        labels["skill.role"] = role
    if role in _common.TASK_ROLES:
        labels["herdr.split"] = "auto"
        if plan["owner"]:
            labels[COORDINATOR_LABEL] = plan["owner"]
    if plan["model"]:
        labels["agent.model"] = plan["model"]
        if plan["thinking"]:
            labels["agent.thinking"] = plan["thinking"]
    return labels


def new_name(plan):
    """The old name of the agent. The next free number of its role when a live terminal has that name, or when `hc run`
    refuses it: another character, or the form of a terminal ID."""
    old = plan["info"].get("name")
    if old and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", old) and not re.fullmatch(r"t[0-9][a-z0-9]*", old):
        state, terminal = core_get(old)
        if state == "not_found" or state == "ok" and terminal.get("state") != "live":
            return old
        if state != "ok":
            refuse(f"herdr-core cannot say whether the name {old} is free")
    return spawn.app_name(plan["space_name"], plan["role"], False, None) if plan["role"] else None


def new_space():
    return "sp" + uuid.uuid4().hex


def space_wanted(opts, info):
    return opts["space"] or _common.workspace_label(info["workspace_id"])


def make_plan(opts, fresh, first=None):
    """The plan of the move, or a refusal. `fresh`: the ID of the space when none has the name. `first`: the agent that the
    command found at its start."""
    info = settled_agent(opts["pane"])
    if first and any(info[key] != first[key] for key in SAME_AGENT):
        refuse(f"{opts['pane']} now has another agent or session than at the start of this command")
    record = old_record(info)
    plan = {"claude": claude_launch, "pi": pi_launch}[info["harness"]](info, record)
    prompt = option(plan["args"], "--append-system-prompt-file")
    if info["harness"] == "pi" and record.get("access"):
        prompt = option(plan["args"], "--append-system-prompt")
    if not os.path.isdir(plan["cwd"]):
        refuse(f"the folder {plan['cwd']} of the session does not exist any more, and the new terminal starts there")
    if prompt and not os.path.isfile(prompt):
        refuse(f"the role prompt {prompt} of the session does not exist any more")
    if not _common.hc_command():
        refuse("herdr-core is not in PATH")
    plan.update(info=info, record=record, role=old_role(info, record), prompt=prompt,
                space_name=space_wanted(opts, info))
    space, terminals = find_space(plan["space_name"])
    plan["space"], plan["new_space"] = space or fresh, not terminals
    if space == plan["space_name"]:
        plan["space_name"] = core_project(terminals[0])
    check_coordinator(plan, terminals)
    owner = other_coordinator(terminals, None)
    plan["owner"] = owner["address"] if owner else None
    plan["labels"] = new_labels(plan, terminals)
    plan["name"] = new_name(plan)
    plan["resume"] = f"cd {shlex.quote(plan['cwd'])} && " + shlex.join(
        spawn.launch_argv({}, plan["program"], plan["args"], plan["cwd"], plan["env"]))
    if plan.get("unknown_arguments"):
        print("move.py: to move the session by hand, end the agent, then run this command with the missing arguments in a "
              f"terminal of herdr-core:\n  {plan['resume']}", file=sys.stderr)
        refuse("Pi was started with other arguments than move.py knows (the length of its start command shows it)")
    try:
        processes = below(info["pid"])
        plan["waits"], plan["ends"] = wait_lines(open_waits(processes)), ending(info, processes)
    except ValueError as exc:
        plan["waits"], plan["ends"] = [f"open waits: the processes of the agent cannot be listed ({exc})"], "the agent process"
    return plan


def show(plan):
    info = plan["info"]
    print(f"old pane:     {info['pane_id']} {info.get('name') or ''} ({info['agent_status']}, {info['harness']} process {info['pid']})")
    print(f"session:      {info['sid']}")
    print(f"model, level: {plan['model'] or 'default'}, {plan['thinking'] or 'default'}")
    print(f"account:      {plan['account'] or 'default'}")
    print(f"permissions:  {plan['mode'] or 'default'}")
    print(f"role:         {plan['role'] or 'none'} (role prompt: {plan['prompt'] or 'none'})")
    print(f"folder:       {plan['cwd']}")
    print(f"space:        {plan['space_name']} ({'new' if plan['new_space'] else 'exists'}, {plan['space']})")
    print(f"new name:     {plan['name'] or 'none'}")
    print(f"ends:         {plan['ends']}")
    print("\n".join(plan["waits"]))
    for note in plan["notes"]:
        print(f"note: {note}")
    print(f"command that resumes the session by hand:\n  {plan['resume']}", flush=True)


def process_handle(pid):
    """A pidfd of the process, or None where the system has none (macOS). It names this process also after its end, so the
    signal and the wait cannot reach another process with the same number."""
    try:
        return os.pidfd_open(pid)
    except (AttributeError, OSError):
        return None


def end_process(pid, handle):
    """True when the process ended after SIGTERM. An entry of /proc that cannot be read is no proof of the end."""
    try:
        if handle is None:
            os.kill(pid, signal.SIGTERM)
        else:
            signal.pidfd_send_signal(handle, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except OSError as exc:
        refuse(f"process {pid} takes no signal ({exc})")
    if handle is not None:
        poll = select.poll()
        poll.register(handle, select.POLLIN)
        return any(event & select.POLLIN for _, event in poll.poll(END_SECONDS * 1000))
    end = time.monotonic() + END_SECONDS
    while not _common.absent_pid(pid):
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)
    return True


def start_terminal(plan):
    """(address, answer of `hc run`) of the new terminal. RuntimeError only when `hc run` certainly started nothing: the
    program hc did not start, or its error is one of RUN_REFUSALS. After each other answer or exception the terminal can
    exist, so it is looked up by a label of its own; (None, why) when it does not show up."""
    program = spawn.app_command({}, plan["program"], plan["args"], plan["cwd"], plan["env"])
    mark = uuid.uuid4().hex
    run = spawn.terminal_run(plan["name"], plan["cwd"], dict(plan["labels"], **{"skill.move": mark}), "--no-parent", "--no-notify")
    try:
        code, data, raw = hc(*run, "--", *program, timeout=60, not_started=None)
    except (Exception, KeyboardInterrupt) as exc:
        code, data, raw = "unknown", None, f"{type(exc).__name__} {exc}"
    if code == 0 and isinstance(data, dict) and core_local(data.get("address")):
        return data["address"], data
    why = f"hc run ended with exit {code}: {raw[:300]}"
    if code is None or code and core_error_kind(data) in RUN_REFUSALS:
        raise RuntimeError(why)
    end = time.monotonic() + LOOK_SECONDS
    while True:
        try:
            _, found, _ = hc("ls", "--json", "--label", f"skill.move={mark}", timeout=20)
            rows = [row for row in found["terminals"] if isinstance(row, dict)]
        except Exception:  # no readable answer: look again
            rows = []
        address = next((row["address"] for row in rows if core_local(row.get("address"))), None)
        if address:
            return address, {}
        if time.monotonic() >= end:
            return None, why
        time.sleep(1)


def write_new_record(plan, address, data):
    """Write the pane record of the new terminal. None, or how to finish the move when it could not be written."""
    role, record = plan["role"], None
    if not role:
        return None
    try:
        info, space, name = plan["info"], plan["space"], plan["name"]
        record = {k: v for k, v in plan["record"].items() if k not in OLD_PANE_FIELDS}
        if role == "coordinator":
            mine = core_coordinator_record({"address": address}, space, info["harness"])
            if record.get("access"):
                del mine["self"]  # spawn.py started this coordinator, init.py did not claim it
            record.update(mine)
        else:
            record.setdefault("session", "subagent")
            record["owner_pane_id"] = plan["owner"]
        record.update(role=role, harness=info["harness"], name=name, say=say_name(name), cwd=plan["cwd"], tab=role,
                      pane_label=pane_label(name, plan["program"] if plan["account"] else info["harness"], plan["model"],
                                            plan["thinking"]),
                      model=plan["model"], thinking=plan["thinking"], workspace=plan["space_name"], workspace_id=space,
                      executable=plan["program"], session_env=plan["env"], backend="herdr-core",
                      moved_from=info["pane_id"])
        record = spawn.terminal_record(address, data, record)
    except Exception as exc:  # the session runs already, so this is no failed start
        return (f"the pane record of {address} could not be built ({type(exc).__name__}: {exc}). The terminal runs, but it has "
                f"no record of its role {role}, its name {plan['name']} and its space {plan['space']}. Do not resume the "
                f"session a second time. The old record stays: {record_path(plan['info']['pane_id'])}. Show this to the user")
    try:
        _common.write_record(address, record)
    except Exception as exc:
        path, old = record_path(address), record_path(plan["info"]["pane_id"])
        why = (f"the pane record of {address} could not be written ({exc}). Without it the terminal has no proven role. Do not "
               "resume the session a second time. ")
        if not isinstance(record.get("created_ms"), int):
            return (f"{why}The record is not complete: the creation time of the terminal (created_ms) could not be read. The "
                    f"old record stays: {old}. Show this to the user")
        return (f"{why}Remove the cause, then write the record with this command:\n  "
                f"mkdir -p {shlex.quote(os.path.dirname(path))} && printf %s {shlex.quote(json.dumps(record))} > "
                f"{shlex.quote(path)}\nThen delete the old record {old}, unless a new agent runs in that pane")
    return None


def session_state(plan, terminal):
    """"same", "other" or None (not known yet) for the session that the new terminal runs."""
    info, status = plan["info"], terminal.get("status") or {}
    if info["harness"] == "claude":
        sid = _common.task_session_id(terminal)
        return None if not sid else "same" if sid == info["sid"] else "other"
    chat = (terminal.get("records") or {}).get("desktop-chat")
    path = chat.get("msg") if isinstance(chat, dict) else None
    if isinstance(path, str) and path.endswith(".jsonl"):
        return "same" if os.path.realpath(path) == os.path.realpath(info["file"]) else "other"
    # Without the chat extension of the app, a ready Pi has opened the session file that its command names.
    return "same" if status.get("app") == "pi" and status.get("state") in ("idle", "done") else None


def wait_session(plan, address):
    """("moved" | "ended" | "unproven" | "unknown", detail) of the new terminal. "ended" only when herdr-core shows its end."""
    end, detail = time.monotonic() + START_SECONDS, "it gave no session ID"
    while True:
        try:
            state, terminal = core_get(address)
            live = state == "ok" and terminal.get("state") == "live"
            session = session_state(plan, terminal) if live else None
            status = (terminal.get("status") or {}).get("state") if live else None
        except Exception as exc:  # an answer that cannot be read says nothing about the terminal
            state, live, detail = "error", False, f"its state cannot be read ({type(exc).__name__})"
        if state == "not_found":  # a core that restarted can have lost its newest terminal
            return "unknown", f"herdr-core does not know the terminal {address} any more"
        if state == "ok" and not live:
            return "ended", "the agent ended at once"
        if live:
            if session == "other":
                return "unproven", "it runs another session"
            if status == "blocked":
                return "unproven", "it waits on a question"
            if session == "same" and status in ("idle", "done", "working"):
                return "moved", status
        if time.monotonic() >= end:
            return "unproven", detail
        time.sleep(1)


def move(opts):
    """move.py --go."""
    with checks():
        first = settled_agent(opts["pane"])
        space = find_space(space_wanted(opts, first))[0] or new_space()
    for _ in range(3):
        with contextlib.ExitStack() as locks:
            try:
                locks.enter_context(locked_file(ledger_dir(space), "coordinator-claim.lock", "coordinator claim lock",
                                                LOCK_SECONDS))
                locks.enter_context(locked_file(os.path.join(_common.STATE_DIR, "locks"), "spawn-core.lock",
                                                "core pane creation lock", spawn.SPAWN_LOCK_SECONDS))
            except LedgerError as exc:
                refuse(str(exc))
            # The whole plan under the locks: another move or launch can have made the space or its coordinator meanwhile.
            with checks():
                plan = make_plan(opts, space, first)
            if plan["space"] != space:  # the lock of the other space is the right one
                space = plan["space"]
                continue
            show(plan)
            old = plan["info"]
            handle = process_handle(old["pid"])
            try:
                with checks():
                    last_check(plan)
                ended = end_process(old["pid"], handle)
            finally:
                if handle is not None:
                    os.close(handle)
            if not ended:
                print(f"move.py: process {old['pid']} still runs {END_SECONDS} s after SIGTERM, so no new terminal was started. "
                      "It can still end. When it has ended, run the command above to resume the session.", file=sys.stderr)
                sys.exit(EXIT["still_runs"])
            print("the old process has ended", flush=True)
            try:
                address, data = start_terminal(plan)
            except (Exception, SystemExit) as exc:  # no terminal exists, so the session has no process
                failed(plan, exc)
            if not address:
                not_known(plan, data)
            unfinished = write_new_record(plan, address, data)
        break
    else:
        refuse("the space changed three times during the checks")
    result, detail = wait_session(plan, address)
    if result == "ended":
        remove_record(address)
        failed(plan, f"{detail}. Read its screen with `hc read {address}`")
    if result == "unknown":
        not_known(plan, detail)
    print(f"new terminal: {address} {plan['name'] or ''}")
    if unfinished:
        print(f"move.py: the move is not complete: {unfinished}", file=sys.stderr)
    if result == "unproven":
        print(f"move.py: the old process has ended, and the new terminal {address} runs, but {detail}. Read it with "
              f"`hc read {address}` and show a question to the user. Only when no agent runs there, resume by hand:\n"
              f"  {plan['resume']}", file=sys.stderr)
        sys.exit(EXIT["unproven"])
    if unfinished:
        sys.exit(EXIT["incomplete"])
    pane = plan["info"]["pane_id"]
    if plan["record"] and read_record(pane) == plan["record"]:  # else it belongs to a new agent of the pane
        try:
            remove_record(pane)
        except OSError as exc:
            print(f"note: the old record {record_path(pane)} could not be removed ({exc}): delete it")
    print(f"moved: the terminal runs the session {plan['info']['sid']} ({detail})")


def not_known(plan, why):
    print(f"move.py: the old process has ended, and it is not known whether a new terminal runs ({why}). Check `hc ls` first: "
          f"look for {plan['name'] or 'the session'} in {plan['labels']['where']}. Two agents on one session damage it. Only "
          f"when no such terminal is there, resume by hand:\n  {plan['resume']}", file=sys.stderr)
    sys.exit(EXIT["unknown"])


def failed(plan, why):
    print(f"move.py: the old process has ended, and the start in herdr-core failed: {why}\n"
          f"Resume the session by hand:\n  {plan['resume']}", file=sys.stderr)
    sys.exit(EXIT["failed"])


def main():
    opts = parse(sys.argv[1:])
    require_handoff_ready(require_backend("move", core=True), "move")
    if opts["go"]:
        return move(opts)
    with checks():
        show(make_plan(opts, new_space()))
    print("Nothing was changed. Run the same command with --go to move the session.")


if __name__ == "__main__":
    main()

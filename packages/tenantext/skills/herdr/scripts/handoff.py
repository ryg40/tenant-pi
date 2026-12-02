#!/usr/bin/env python3
"""Hand the work of this coordinator pane to a new coordinator, then close this pane.

Usage: handoff.py --file <handoff.md> [--harness claude|pi|agy] [--account 1|2] [--model NAME] [--thinking LEVEL]
                  [--timeout SECONDS] [--roles ROLE:HARNESS:MODEL[:THINKING],...]

1. Checks: inside Herdr, this pane is a coordinator (a record of init.py or spawn.py), and the
   handoff file exists and is not empty. A bad --roles or --account value fails first. A failed check starts
   nothing. --account applies only when the harness of the new coordinator is claude.
2. Appends the open task panes of the workspace to the handoff file. A rerun replaces that section.
   With --roles (the Role models choices of the owner, from role_set.py) it also writes the section
   "## Role models of the owner": the spawn.py inputs of each role. The harness field claude1 or claude2 gives
   `--harness claude --account 1` or `2` there. Without --roles it removes that section.
3. Starts the new coordinator with spawn.py --role coordinator (model and thinking: the request,
   else models.json, as spawn.py resolves them). The harness defaults to the harness of this pane.
   --account 1 or 2 goes to spawn.py, which starts the program claude1 or claude2 in place of claude.
   The new coordinator starts in the start folder of this pane, not in the last `cd` of its shell tool
   (start_folder).
4. Sends the start prompt with ask.py and waits up to --timeout seconds (default 900).
5. Success: ask.py exit 0 and a reply line that starts with the marker of contract.json. Then it
   appends the record to handoffs.jsonl beside the handoff file (status "recorded", key "roles" with the
   raw --roles value and key "account" when given), sends the second
   prompt with ask.py --timeout 45, prints the result line, and closes this pane by its ID as the last
   step. The second send succeeds on ask.py exit 124 (the turn still works), exit 0 with a new reply
   that is no API error, or exit 4 after a sent prompt (the line prefix blocked_line_prefix of contract.json):
   the new coordinator asks the owner, and the result line says so. Exit 4 with the prefix not_sent_line_prefix
   (the prompt was not sent) and a hung or missing ask.py are failures.
   Any failure closes nothing and leaves both panes open. A failed second send appends a line with
   status "failed" and the cause.

On herdr-core (a pane of the Herdr app, no HERDR_ENV) the steps are the same: the caller is a local pane of
the app with a valid coordinator record, the open panes are the live local terminals of its space, spawn.py
starts the new coordinator in the tab of the caller, and the last step is `hc kill` of the caller's own
terminal. Two records differ here: the local record of this skill (removed before the kill) and the core record
of the terminal. Directly before the kill, handoff.py starts a helper process for a best-effort cleanup: it waits
up to 60 seconds until the core shows the own terminal as finished, then removes its core record with `hc rm`, but
only when its labels name the role coordinator and the own space. A failed kill writes the local record back and
exits with close_failed; the helper removes nothing while the terminal stays live. A failed `hc rm` changes no
exit code.

Exit codes: see the `handoff` entry of contract.json.
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _common import (CONTRACT, ROLES, agent_info, core_error_kind, core_harness, core_record, core_role,  # noqa: E402
                     core_terminals, error_code, exit_codes, hc, herdr, herdr_app_pane, live_agents, parent_pid,
                     read_record, remove_record, require_backend, say_name, tabs, write_record)

EXIT = exit_codes("handoff")
SPAWN_EXIT = exit_codes("spawn")
MARKER = CONTRACT["handoff"]["accepted_marker"]
ASK_EXIT = exit_codes("ask")
NO_REPLY_LINES = (CONTRACT["ask"]["no_new_reply_line"], CONTRACT["ask"]["no_transcript_line"])
API_ERROR_NOTE = CONTRACT["ask"]["api_error_note"]
# On ask.py exit 4, the first word of its line before the screen: the prompt was not sent, or it was sent and the
# target then stopped on a question or an approval.
NOT_SENT_PREFIX = CONTRACT["ask"]["not_sent_line_prefix"]
BLOCKED_PREFIX = CONTRACT["ask"]["blocked_line_prefix"]
REPLY_LINE = "--- reply ---\n"
HARNESSES = ("claude", "pi", "agy")
# The values of --account: the values of spawn.py --account (claude1 or claude2 in place of claude).
ACCOUNTS = ("1", "2")
# The second prompt only has to start a turn: ask.py waits this long, then exit 124 means the turn still works.
SEND_SECONDS = 45
# ask.py ends by itself at --timeout; this extra time only guards against a hung ask.py.
ASK_GRACE = 300
SECTION = "## Open panes at the handoff"
ROLES_SECTION = "## Role models of the owner"
ROLES_HARNESSES = ("pi", "claude", "agy")
# The harness field of --roles for an account slot of claude: claude1 or claude2 (as the owner says it).
ROLES_ACCOUNTS = {f"claude{n}": n for n in ACCOUNTS}
TASK_ROLES = ("researcher", "scout", "worker", "reviewer")
# After `hc kill` of the own terminal the helper waits this long for the state "finished", then gives up.
REMOVE_SECONDS = 60


def fail(msg, code):
    print(f"handoff failed: {msg}")
    sys.exit(code)


def parse(argv):
    opts = {"file": None, "harness": None, "account": None, "model": None, "thinking": None, "timeout": "900",
            "roles": None}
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
        fail(f"--harness must be one of {', '.join(HARNESSES)}", EXIT["usage"])
    if opts["account"] is not None:
        if opts["account"] not in ACCOUNTS:
            fail(f"--account must be one of {', '.join(ACCOUNTS)}", EXIT["usage"])
        if opts["harness"] and opts["harness"] != "claude":
            fail(f"--account applies only to --harness claude, not to --harness {opts['harness']}", EXIT["usage"])
    try:
        opts["timeout"] = int(opts["timeout"])
    except ValueError:
        opts["timeout"] = 0
    if opts["timeout"] <= 0:
        fail("--timeout must be a positive number of seconds", EXIT["usage"])
    return opts


def parse_roles(value):
    """Parse `<role>:<harness>:<model>[:<thinking>],...` into [(role, harness, model, thinking or None, account
    or None)].

    The harness field claude1 or claude2 gives the harness claude and the account 1 or 2. A bad form, an unknown
    role, a role two times, an empty field, an unknown harness or an account on another harness exits with usage."""
    out = []
    for part in value.split(","):
        fields = part.split(":")
        if len(fields) not in (3, 4) or not all(f and f == f.strip() for f in fields):
            fail(f"bad --roles part {part!r}: give role:harness:model[:thinking]", EXIT["usage"])
        role, harness, model = fields[:3]
        if role not in TASK_ROLES:
            fail(f"bad --roles part {part!r}: the role must be one of {', '.join(TASK_ROLES)}", EXIT["usage"])
        if any(r[0] == role for r in out):
            fail(f"bad --roles value: the role {role} is there two times", EXIT["usage"])
        account = ROLES_ACCOUNTS.get(harness)
        if account:
            harness = "claude"
        elif harness not in ROLES_HARNESSES:
            fail(f"bad --roles part {part!r}: the harness must be one of "
                 f"{', '.join(ROLES_HARNESSES + tuple(ROLES_ACCOUNTS))}; an account applies only to claude",
                 EXIT["usage"])
        out.append((role, harness, model, fields[3] if len(fields) == 4 else None, account))
    return out


def check_caller():
    """Return (pane id, workspace id, harness) of the calling coordinator pane. Exit with usage otherwise."""
    if os.environ.get("HERDR_ENV") != "1":
        fail("not inside a Herdr pane (HERDR_ENV is not 1)", EXIT["usage"])
    me = os.environ.get("HERDR_PANE_ID")
    record = read_record(me) if me else None
    if not record or record.get("pane_id") != me or record.get("role") != "coordinator":
        fail(f"pane {me} is not a coordinator: no coordinator record of init.py or spawn.py. Run init.py first.",
             EXIT["usage"])
    info = agent_info(me) or {}
    harness = info.get("agent") or record.get("harness")
    harness = "pi" if harness == "pi-bolt" else harness
    return me, record.get("workspace_id"), harness


def check_core_caller(found):
    """Return (address, space, harness) of the calling coordinator on herdr-core. Exit with usage otherwise.

    The caller is a local pane of the Herdr app (herdr_app_pane) whose valid record (core_record) has the role
    coordinator and the space of the pane.
    """
    me = herdr_app_pane(found)
    address = (me or {}).get("address") or found.get("terminal")
    record = core_record(dict(me, address=address)) if me else None
    space = ((me or {}).get("labels") or {}).get("herdr.space")
    if not record or record.get("role") != "coordinator" or record.get("workspace_id") != space:
        fail(f"terminal {address} is not a coordinator pane of the Herdr app: no valid coordinator record of "
             "init.py or spawn.py. Run init.py first.", EXIT["usage"])
    harness = core_harness(me) or record.get("harness")
    harness = "pi" if harness == "pi-bolt" else harness
    return address, space, harness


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
        if pid == me or role == "coordinator" or not (p.get("agent") or record):
            continue
        lines.append(f"- `{pid}` {names.get(pid, '-')}, role {role or '-'}, status {p.get('agent_status') or '-'}, "
                     f"cwd `{p.get('cwd') or '-'}`")
    return lines


def core_open_panes(space, me):
    """On herdr-core: one line for each live local terminal of the space that is not `me`, no coordinator, and
    hosts an agent or has a valid record. The source is the one of panes.py: core_terminals(space).
    """
    terminals = core_terminals(space)
    if terminals is None:
        fail("could not list the herdr-core terminals of the space", EXIT["usage"])
    lines = []
    for t in terminals:
        address = t.get("address")
        role = core_role(t)
        if address == me or role == "coordinator" or not ((t.get("status") or {}).get("app") or core_record(t)):
            continue
        lines.append(f"- `{address}` {t.get('name') or '-'}, role {role or '-'}, "
                     f"status {(t.get('status') or {}).get('state') or '-'}, cwd `{t.get('cwd') or '-'}`")
    return lines


def cut_section(text, heading=SECTION):
    """The text without an earlier section `heading`, up to the next `# ` or `## ` heading or the end."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.rstrip() == heading), None)
    if start is None:
        return text
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith(("# ", "## "))), len(lines))
    return "".join(lines[:start] + lines[end:])


def roles_section(role_models):
    """The section ROLES_SECTION for the parsed --roles value, or "" without one."""
    if not role_models:
        return ""
    lines = []
    for role, harness, model, thinking, account in role_models:
        inputs = (f"--harness {harness}" + (f" --account {account}" if account else "") + f" --model {model}"
                  + (f" --thinking {thinking}" if thinking else ""))
        lines.append(f"- {role}: `{inputs}`")
    roles = {r[0] for r in role_models}
    if "researcher" in roles and "scout" not in roles:
        lines.append("- scout: the researcher choice also applies to the scout.")
    body = "\n".join(lines)
    return (f"\n{ROLES_SECTION}\n\nThe owner chose these in the window \"Role models\" at this handoff.\n\n"
            f"{body}\n\nStart each pane of these roles with these inputs. They come before the local models file "
            "and before your memory of earlier defaults. A later word of the owner for one task or one role comes "
            "before them. A role with no line here uses the request or the local models file.\n")


def append_panes(path, text, lines, role_models=None):
    body = "\n".join(lines) if lines else "- none"
    section = (f"\n{SECTION}\n\n{body}\n\nCollect their replies with `ask.py <pane-id> --wait-only` or "
               "`last-reply.py <pane-id>`; do not send them a second task.\n")
    # An older roles section goes in each case (a handoff file can be a copy of an earlier one).
    kept = cut_section(cut_section(text), ROLES_SECTION).rstrip("\n") + "\n"
    section = roles_section(role_models) + section
    path = os.path.realpath(path)  # a symlinked handoff file stays a link; its target gets the text
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".handoff-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(kept + section)
        os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        os.replace(tmp, path)
    except OSError as exc:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        fail(f"cannot append the open panes to {path}: {exc.strerror}", EXIT["usage"])


def spawned_terminal(record):
    """True when spawn.py started the herdr-core terminal: its argv has the form of app_command in spawn.py.

    Not the `cwd` of the skill record: role_set.py --coordinator can write that record again without it. A record
    with no argv counts as spawned, so start_folder keeps its `cwd`.
    """
    argv = record.get("argv")
    return not isinstance(argv, list) or not argv or argv[1:3] == ["-ic", 'exec "$@"']


def agent_folder(root, pid=None):
    """The working folder of the agent process: the nearest ancestor of `pid` (default: this process), up to the
    terminal process `root`, whose program is a harness. None when there is none, or without /proc (macOS)."""
    pid = os.getpid() if pid is None else pid
    seen = set()
    while isinstance(pid, int) and pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
                name = f.read().strip()
            if name in HARNESSES:
                folder = os.readlink(f"/proc/{pid}/cwd")
                return folder if os.path.isdir(folder) else None  # a deleted folder starts nothing
        except OSError:
            return None  # no /proc (macOS), or the process is not readable: the caller keeps the folder of `hc get`
        if pid == root:
            return None
        pid = parent_pid(pid)
    return None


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


def spawn(opts, harness, cwd):
    """Start the new coordinator in `cwd`, the start folder of the caller (start_folder)."""
    cmd = [sys.executable, os.path.join(HERE, "spawn.py"), "--harness", harness, "--role", "coordinator",
           "--cwd", cwd]
    for key in ("account", "model", "thinking"):
        if opts[key]:
            cmd += [f"--{key}", opts[key]]
    p = subprocess.run(cmd, capture_output=True, text=True)
    sys.stderr.write(p.stderr)
    out = {}
    for line in reversed(p.stdout.splitlines()):
        try:
            out = json.loads(line)
            break
        except json.JSONDecodeError:
            continue
    pane, name = out.get("pane_id"), out.get("name")
    if p.returncode == SPAWN_EXIT["startup_question"]:
        fail(f"spawn.py exit 4, the new coordinator stopped at a startup question; new pane {pane} {name}. "
             "Both panes stay open.", EXIT["startup_question"])
    if p.returncode != 0:
        err = (p.stderr.strip().splitlines() or ["no output"])[-1]
        fail(f"spawn.py exit {p.returncode}: {err[:200]}; no new pane", EXIT["spawn_failed"])
    if not pane:
        fail("spawn.py exit 0, but its output has no pane ID; read `panes.py`", EXIT["spawn_failed"])
    return pane, name


def start_prompt(path, me):
    return (f"Read the handoff file {path}. You take over the coordinator work from pane {me} and the open "
            f"panes that the file lists. Reply with one line that starts with {MARKER} and names your first next "
            "step. Then end the turn and wait for the second prompt; do not start the work yet.")


def accepted(stdout):
    """True when the reply part of the ask.py output has a line that starts with the marker."""
    _, sep, reply = stdout.partition(REPLY_LINE)
    return bool(sep) and any(line.strip().startswith(MARKER) for line in reply.splitlines())


def ask(pane, prompt, timeout, grace=ASK_GRACE):
    """Return (exit code, stdout) of ask.py, or (None, cause) when ask.py did not end or did not start."""
    cmd = [sys.executable, os.path.join(HERE, "ask.py"), pane, "--text", prompt, "--timeout", str(timeout)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + grace)
    except subprocess.TimeoutExpired:
        return None, f"ask.py did not end within {timeout + grace} seconds"
    except OSError as exc:
        return None, f"ask.py did not start: {exc.strerror}"
    return p.returncode, p.stdout


def record_handoff(path, me, pane, name, status, cause=None, roles=None, account=None):
    """Append one line to handoffs.jsonl beside the handoff file. Status: recorded, or failed with a cause."""
    record_file = os.path.join(os.path.dirname(path), "handoffs.jsonl")
    entry = {"time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "old_pane_id": me, "new_pane_id": pane, "new_name": name, "handoff_file": path, "status": status}
    if roles is not None:
        entry["roles"] = roles
    if account is not None:
        entry["account"] = account
    if cause:
        entry["cause"] = cause
    with open(record_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return record_file


def second_prompt(path, record_file, me):
    return (f"The handoff is recorded in {record_file}. The previous coordinator pane {me} closes now. "
            f"Continue the work of the handoff file {path}.")


def send_second(pane, prompt):
    """Send the prompt with ask.py. Return (True, "") when the new coordinator works on it, and (True, "question")
    when it has the prompt and waits on a question or an approval.

    Success: exit 124 (delivered, the turn still works after SEND_SECONDS), exit 0 with a new reply, or exit 4 whose
    first prefixed line starts with BLOCKED_PREFIX (sent, then a question). Exit 4 with NOT_SENT_PREFIX or with
    neither prefix (not sent), a busy pane (3), no turn (5), an API error (6 or the note of exit 0), a hung or
    missing ask.py and every other result are failures. The markers count only before the reply line.
    """
    code, out = ask(pane, prompt, SEND_SECONDS)
    if code is None:
        return False, out
    if code == ASK_EXIT["timeout"]:
        return True, ""
    if code == ASK_EXIT["reply"]:
        head = out.partition(REPLY_LINE)[0]
        if any(line in head for line in NO_REPLY_LINES):
            return False, "ask.py exit 0 without a new reply"
        if API_ERROR_NOTE in head:
            return False, "ask.py exit 0, the reply is an API error"
        return True, ""
    if code == ASK_EXIT["blocked"]:
        # ask.py prints its prefixed line before the screen tail, so the first one decides.
        head = out.partition(REPLY_LINE)[0]
        first = next((line for line in head.splitlines() if line.startswith((NOT_SENT_PREFIX, BLOCKED_PREFIX))), "")
        if first.startswith(BLOCKED_PREFIX):
            return True, "question"
        return False, "ask.py exit 4, the new coordinator waits on a question or an approval"
    return False, f"ask.py exit {code}"


def remove_when_finished(address, space, seconds=REMOVE_SECONDS, pause=1.0):
    """The helper: wait until the terminal `address` is finished or gone, then remove its record from the core.

    It runs `hc rm` one time, and only when `hc get` shows all three facts: the state "finished", the label
    skill.role "coordinator" and the label herdr.space `space`. A terminal that the core no longer knows needs no
    removal. A terminal that stays live (a failed kill), of another space or of another role is never removed.
    Return True when it ran `hc rm`.
    """
    end = time.time() + seconds
    while True:
        code, data, raw = hc("get", address, "--json", timeout=20)
        if core_error_kind(data) == "not_found":
            return False
        if code == 0 and isinstance(data, dict) and data.get("state") == "finished":
            labels = data.get("labels") or {}
            if labels.get("skill.role") != "coordinator" or labels.get("herdr.space") != space:
                return False
            hc("rm", address, "--json", timeout=20)  # housekeeping: a failed removal changes nothing
            return True
        if time.time() >= end:
            return False
        time.sleep(pause)


# Starts the command of its arguments in a new session and exits at once (a double fork). So the helper is no
# descendant of the caller: Claude Code ends the process tree of its background command when the terminal dies,
# and a new session alone does not take the helper out of that tree. No signal ever goes to the helper: after a
# failed kill it sees a live terminal, removes nothing and ends after REMOVE_SECONDS.
DETACH = ("import subprocess, sys; subprocess.Popen(sys.argv[1:], start_new_session=True, "
          "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")


def start_removal(address, space):
    """Start the helper outside the process tree of this command. Best effort: every error is ignored."""
    code = ("import sys; sys.path.insert(0, {here!r}); import handoff; "
            "handoff.remove_when_finished(sys.argv[2], sys.argv[1])").format(here=HERE)
    try:
        mid = subprocess.Popen([sys.executable, "-c", DETACH, sys.executable, "-c", code, space, address], cwd=HERE,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return  # housekeeping: the handoff still closes this terminal
    try:
        mid.wait(timeout=10)
    except (OSError, subprocess.SubprocessError):
        try:
            mid.kill()  # a hung intermediate does not stay
            mid.wait(timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def main():
    opts = parse(sys.argv[1:])  # before any other action: a bad argument starts and changes nothing
    found = require_backend("handoff", core=True)
    on_core = found["backend"] == "core"
    me, workspace, own_harness = check_core_caller(found) if on_core else check_caller()
    path, text = check_file(opts["file"])
    harness = opts["harness"] or own_harness
    if harness not in HARNESSES:
        fail(f"cannot tell the harness of pane {me} ({harness}); give --harness claude, pi or agy",
             EXIT["usage"])
    if opts["account"] and harness != "claude":
        fail(f"--account applies only to the harness claude, and pane {me} runs {harness}; give --harness claude",
             EXIT["usage"])

    append_panes(path, text, core_open_panes(workspace, me) if on_core else open_panes(workspace, me),
                 opts.get("role_models"))
    pane, name = spawn(opts, harness, start_folder(found, me))
    say = say_name(name)
    new = f"new pane {pane} {name}{f' ({say})' if say else ''}; both panes stay open"

    code, out = ask(pane, start_prompt(path, me), opts["timeout"])
    if code is None:
        fail(f"{out}; {new}. Read it with `ask.py {pane} --wait-only` or `last-reply.py {pane}`.",
             EXIT["not_accepted"])
    if code != 0:
        fail(f"ask.py exit {code}; {new}. Read it with `ask.py {pane} --wait-only` or `last-reply.py {pane}`.",
             EXIT["not_accepted"])
    if not accepted(out):
        fail(f"the reply has no line that starts with {MARKER}; {new}. Read it with `last-reply.py {pane}`.",
             EXIT["not_accepted"])
    try:
        record_file = record_handoff(path, me, pane, name, "recorded", roles=opts["roles"], account=opts["account"])
    except OSError as exc:
        fail(f"cannot write handoffs.jsonl beside {path}: {exc.strerror}; {new}", EXIT["record_failed"])
    ok, why = send_second(pane, second_prompt(path, record_file, me))
    if not ok:
        try:
            record_handoff(path, me, pane, name, "failed", f"second prompt: {why}", roles=opts["roles"],
                           account=opts["account"])
        except OSError:
            pass  # exit 7 stays; the line below names the cause
        fail(f"the second prompt failed ({why}); {new}. Read the new pane with `last-reply.py {pane}`.",
             EXIT["send_failed"])

    waits = f" The new coordinator {pane} waits on a question or an approval." if why else ""
    print(f"handoff done: old pane {me}, new pane {pane} {name}{f' ({say})' if say else ''}, record {record_file}. "
          f"Closing {me}.{waits}", flush=True)
    own = read_record(me)
    remove_record(me)  # as close.py does: a later pane with this ID is no coordinator
    # The last step: this is the pane of the caller, so the close ends this command.
    if on_core:
        # The kill ends this command, so a detached helper removes the finished core record of the own terminal.
        start_removal(me, workspace)
        code, data, raw = hc("kill", me, "--json", timeout=30)
        failed = code != 0 or core_error_kind(data)
        how = f"hc kill {me}"
    else:
        code, data, raw = herdr("pane", "close", me)
        failed = code != 0 or error_code(data)
        how = f"herdr pane close {me}"
    if failed:
        if own:
            write_record(me, own)
        fail(f"{how}: {raw[:200]}; the handoff to {pane} {name} is done", EXIT["close_failed"])


if __name__ == "__main__":
    main()

"""The claude harness (Claude Code) of the herdr skill.

The core edition of the kit leaves this file out (scripts/editions/core.txt): _common.EDITION_HARNESSES then has no
claude, so spawn.py refuses --harness claude and role_set.py offers no claude model label.
"""
import datetime
import glob
import json
import os
import re

# The command that installs the account launchers claude1, claude2 and claude3 of spawn.py --account.
SLOT_INSTALL = "node packages/tenantext/claude-code/install-launcher.mjs --slots"
# Claude Code 2.1.353: the typed command row of /goal, and its arguments. ask.local_row checks the whole row.
CLAUDE_COMMAND = "<command-name>/goal</command-name>"
CLAUDE_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
# The system row of a /goal clear.
CLAUDE_CLEARED = re.compile(r"\s*(?:<local-command-stdout>\s*)?Goal cleared\b")
# What loads a new plugin version in an open session, and its command row in the transcript (open_sessions.py).
RELOAD_STEP = "type /reload-plugins"
RELOAD_COMMAND = "<command-name>/reload-plugins</command-name>"
GOAL_ROWS = ('"goal_status"', CLAUDE_COMMAND, "Goal cleared")  # the transcript rows that goal_carry.py gives to goal_of


def goal_of(rows, _path=None):
    """The last /goal of the rows of a Claude Code transcript: {"text", "set_at", "open"}, or None when the session set none.

    A typed `/goal <text>` writes a `goal_status` row with the text (the condition) at the time of the command. A later
    row of the same text while the goal is open (an evaluation, or the copy after a compaction) is no new start.
    `met: true`, a typed `/goal clear` or its system row "Goal cleared" ends it. Only a row that Claude Code wrote
    itself counts: a message that quotes such a row does not."""
    from ask import local_row
    goal = None
    for row in rows:
        if row.get("type") == "user":
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if (goal and isinstance(content, str) and content.startswith(CLAUDE_COMMAND) and local_row(row)
                    and CLAUDE_ARGS.search(content).group(1).strip() == "clear"):
                goal["open"] = False
            continue
        if (row.get("type") == "system" and row.get("subtype") == "local_command"
                and isinstance(row.get("content"), str) and CLAUDE_CLEARED.match(row["content"])):
            if goal:
                goal["open"] = False
            continue
        status = row.get("attachment") if row.get("type") == "attachment" else None
        if not isinstance(status, dict) or status.get("type") != "goal_status":
            continue
        text, met = status.get("condition"), status.get("met") is True
        if not isinstance(text, str) or not text.strip():
            if goal and met:
                goal["open"] = False
            continue
        if goal and goal["open"] and goal["text"] == text:
            goal["open"] = not met
        else:
            goal = {"text": text, "set_at": row.get("timestamp"), "open": not met}
    return goal


def goal_transcript(agent_pid):
    """The transcript of the Claude Code session of the agent process (its sessions/<pid>.json), else of
    CLAUDE_CODE_SESSION_ID. None when no single file matches."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    roots = [os.environ.get("CLAUDE_CONFIG_DIR"), os.path.expanduser("~/.claude")]
    roots += sorted(glob.glob(os.path.join(glob.escape(state), "claude-accounts", "*")))
    roots = [root for root in roots if root and os.path.isdir(root)]
    sids = []
    for root in roots:
        try:
            with open(os.path.join(root, "sessions", f"{int(agent_pid)}.json"), encoding="utf-8") as f:
                sids.append(json.load(f).get("sessionId"))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    sids.append(os.environ.get("CLAUDE_CODE_SESSION_ID"))
    for sid in sids:
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9-]+", sid):
            continue
        hits = {os.path.realpath(p) for root in roots for p in glob.glob(os.path.join(glob.escape(root), "projects", "*", sid + ".jsonl"))}
        if len(hits) == 1:
            return hits.pop()
    return None


def _epoch(text):
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def load_times(transcript):
    """(installed, reloaded) for open_sessions.py, each as seconds since the epoch or None.

    `installed` is the last update of the tenantext plugin in the configuration folder of the session (the folder
    above `projects/` of its transcript). `reloaded` is the last typed /reload-plugins of the transcript: a row that
    Claude Code wrote itself, never a message that quotes one."""
    from ask import local_row
    root = os.path.expanduser("~/.claude")
    if transcript and "/projects/" in transcript:
        root = transcript.rsplit("/projects/", 1)[0]
    installed = reloaded = None
    try:
        with open(os.path.join(root, "plugins", "installed_plugins.json"), encoding="utf-8") as f:
            entries = json.load(f)["plugins"]["tenantext@tenantext"]
        installed = max(filter(None, (_epoch(entry.get("lastUpdated")) for entry in entries)), default=None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    try:
        with open(transcript or "", encoding="utf-8", errors="replace") as f:
            for line in f:
                if RELOAD_COMMAND not in line:
                    continue
                try:
                    row = json.loads(line)
                    if local_row(row) == "command" and row["message"]["content"].startswith(RELOAD_COMMAND):
                        reloaded = _epoch(row.get("timestamp")) or reloaded
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue  # a damaged row, or a row of another form
    except OSError:
        pass
    return installed, reloaded


# The start options of Claude Code 2.1.358 (`claude --help`, and the two -file forms that it does not list) by the
# values that they take, so that resume_args can tell a value from a first message.
ONE_VALUE = {"--agent", "--agents", "--append-system-prompt", "--append-system-prompt-file", "--autocompact",
             "--debug-file", "--effort", "--fallback-model", "--model", "-n", "--name", "--permission-mode", "--plugin-dir",
             "--plugin-url", "--remote-control-session-name-prefix", "--setting-sources", "--settings", "--system-prompt",
             "--system-prompt-file", "--system-prompt-snapshot"}
MANY_VALUES = {"--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools", "--disallowed-tools",
               "--file", "--mcp-config", "--tools"}
MAYBE_VALUE = {"-d", "--debug", "--prompt-suggestions", "--remote-control"}
NO_VALUE = {"--allow-account-switch", "--allow-dangerously-skip-permissions", "--ax-screen-reader", "--bare", "--brief",
            "--chrome", "--dangerously-skip-permissions", "--disable-slash-commands",
            "--exclude-dynamic-system-prompt-sections", "--ide", "--no-chrome", "--restricted", "--safe-mode",
            "--strict-mcp-config", "--verbose"}
# These name the session or make its folder: --resume with the session ID takes their place.
OTHER_SESSION = {"-c": 0, "--continue": 0, "--fork-session": 0, "--tmux": 0, "--session-id": 1, "-r": None, "--resume": None,
                 "--from-pr": None, "-w": None, "--worktree": None}


def resume_args(args, sid):
    """(arguments, first message or None): the start arguments `args` of a session, changed to resume the session `sid`.

    The session holds its first message already, so the new command leaves it out. ValueError names an option that is
    not in the tables above: its next word can be a value or a message."""
    kept, message, words = ["--resume", sid], [], list(args)
    while words:
        word = words.pop(0)
        if word == "--":
            message += words
            break
        if not word.startswith("-") or word == "-":
            message.append(word)
            continue
        option, equals, _ = word.partition("=")
        if option in ONE_VALUE:
            count = 1
        elif option in MANY_VALUES:
            count = len(words)
        elif option in MAYBE_VALUE:
            count = None
        elif option in NO_VALUE:
            count = 0
        elif option in OTHER_SESSION:
            count = OTHER_SESSION[option]
        else:
            raise ValueError(option)
        taken = [word]
        if not equals:
            if count == 1:
                taken += words[:1]
            else:
                for value in words[:1 if count is None else count]:
                    if value.startswith("-"):
                        break
                    taken.append(value)
            del words[:len(taken) - 1]
        if option not in OTHER_SESSION:
            kept += taken
    return kept, " ".join(message) or None


def project_folder(cwd):
    """The name of the folder below projects/ that holds the sessions of the working folder `cwd`."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


# The choices of --effort and --permission-mode; `default` is an older name of `manual` that the option still takes.
LEVELS = ("low", "medium", "high", "xhigh", "max")
MODES = ("acceptEdits", "auto", "bypassPermissions", "default", "dontAsk", "manual", "plan")

# The words of the footer for each mode, for example `⏸ manual mode on`.
FOOTER_MODES = {"accept edits": "acceptEdits", "auto mode": "auto", "bypass permissions": "bypassPermissions",
                "manual mode": "manual", "plan mode": "plan"}


def screen_mode(screen):
    """The permission mode in the footer of `screen`, or None. Shift+Tab changes it with no row in the transcript.

    The footer is the part below the last border of the input box. The same words above it are text of the conversation."""
    from _common import is_input_rule
    lines = screen.split("\n")
    borders = [i for i, line in enumerate(lines) if is_input_rule(line)]
    footer = "\n".join(lines[borders[-1] + 1:]) if borders else ""
    found = set(re.findall(r"^\s*[⏸⏵]+ (%s) on\b" % "|".join(FOOTER_MODES), footer, re.M))
    return FOOTER_MODES[found.pop()] if len(found) == 1 else None


def last_settings(rows):
    """What the transcript shows last: `model` and `level` of the last reply, the permission `mode`, and `later`, the
    commands /model and /effort after that reply (their choice is in no reply yet)."""
    found = {"model": None, "level": None, "mode": None, "later": []}
    for row in rows:
        if row.get("isSidechain"):
            continue
        message = row.get("message") if isinstance(row.get("message"), dict) else {}
        if row.get("type") == "assistant" and message.get("model") not in (None, "<synthetic>"):
            found.update(model=message["model"], level=row.get("effort"), later=[])
        elif row.get("type") == "user" and isinstance(message.get("content"), str):
            command = re.match(r"<command-name>(/model|/effort)</command-name>", message["content"])
            if command and command[1] not in found["later"]:
                found["later"].append(command[1])
        found["mode"] = row.get("permissionMode") or found["mode"]
    return found


def full_model(name):
    """True for the full name of a model, False for an alias such as `opus`."""
    return name.startswith("claude-")


def same_model(given, last):
    """True when the option --model `given` can have given the model `last` of a reply."""
    base = re.sub(r"\[[^]]*\]$", "", given or "")
    return bool(base) and (base in last.split("-") or last == base or bool(re.fullmatch(re.escape(base) + r"-[0-9]{8}", last)))

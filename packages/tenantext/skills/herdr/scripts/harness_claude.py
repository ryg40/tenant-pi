"""The claude harness (Claude Code) of the herdr skill.

The core edition of the kit leaves this file out (scripts/editions/core.txt): _common.EDITION_HARNESSES then has no
claude, so spawn.py refuses --harness claude and role_set.py offers no claude model label.
"""
import datetime
import glob
import json
import os
import re
import sys
import unicodedata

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


def _project_root(cwd):
    """(the Git root at or above `cwd` or None, the folders whose trust covers that whole repository).

    A linked worktree takes the trust of its main checkout (of the common folder itself for a bare repository), but
    only when the Git folder names this worktree back. The path counts as the .git file spells it, and resolved."""
    folder = cwd
    while not os.path.exists(os.path.join(folder, ".git")):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None, []
        folder = parent
    dot_git, shared = os.path.join(folder, ".git"), []
    if os.path.isfile(dot_git):
        def line(path):
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        text = line(dot_git)
        git_dir = os.path.normpath(os.path.join(folder, text.removeprefix("gitdir:").strip()))
        if text.startswith("gitdir:") and os.path.isfile(os.path.join(git_dir, "commondir")):
            back = os.path.join(git_dir, line(os.path.join(git_dir, "gitdir")))
            if os.path.realpath(back) == os.path.realpath(dot_git):
                common = os.path.normpath(os.path.join(git_dir, line(os.path.join(git_dir, "commondir"))))
                main = os.path.dirname(common) if os.path.basename(common) == ".git" else common
                shared = [main, os.path.realpath(main)]
    return folder, shared


def _projects(path, absent=None):
    """`projects` of one .claude.json, or `absent` with no such key. OSError, ValueError or TypeError when it cannot be
    read as such."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    projects = data.get("projects", absent) if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        raise TypeError("no projects")
    return projects


def _trusted_paths(account):
    """The trusted paths in the configuration of a new pane of `claude` or, with an account, of claude<account>.

    A non-active account gets ~/.claude.json and the trust that its slot copy keeps (claude-code/bin/claude-slot.mjs).
    A path whose entry or value has another shape than Claude Code writes is in doubt, so it counts as trusted: Claude
    Code uses the truth rule of JavaScript, where {} and [] are true."""
    from role_models_text import ACCOUNTS
    home = os.path.expanduser("~")
    store = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state"), "claude-accounts")
    folders = [os.path.join(home, ".claude")]  # the configuration folders that the pane can use
    if account:
        with open(os.path.join(store, "state.json"), encoding="utf-8") as f:
            active = json.load(f)["active"]
        if active not in ACCOUNTS:
            raise ValueError("no active account")  # the launcher of the account then stops with its own message
        if active != account:
            folders.append(os.path.join(store, account))
    elif own := os.environ.get("CLAUDE_CONFIG_DIR"):
        # A slot folder comes from the launcher of the calling session, and a new pane does not get it. Another folder
        # is a setting of the user, which the shell of the new pane can set too: then the trust of either file counts.
        if os.path.dirname(os.path.realpath(own)) != os.path.realpath(store):
            folders.append(own)
    if any(os.path.lexists(os.path.join(folder, ".config.json")) for folder in folders):
        raise ValueError("Claude Code reads this old file in place of .claude.json")
    projects = list(_projects(os.path.join(home, ".claude.json")).items())
    for folder in folders[1:]:
        # A slot copy with no projects adds no trust.
        projects += _projects(os.path.join(folder, ".claude.json"), {} if account else None).items()
    return {path for path, entry in projects if not isinstance(entry, dict)
            or (entry.get("hasTrustDialogAccepted") is not None and entry["hasTrustDialogAccepted"] is not False)}


def untrusted(cwd, account=None):
    """True only when Claude Code surely shows its folder trust question at a start in `cwd`.

    The rule of Claude Code 2.1.358, found with the program itself: a folder is trusted when `projects` of its
    configuration has a true hasTrustDialogAccepted for the real path of the folder or of a folder above it, up to the
    root of its Git repository (outside a repository up to /), or for the main checkout of a linked worktree. A
    trusted folder does not cover a repository below it. Each doubt gives False: the start then goes on, and
    a question shows in the pane."""
    if os.environ.get("CLAUDE_CODE_SANDBOXED"):
        return False  # Claude Code then asks nothing
    try:
        cwd = os.path.realpath(cwd)
        if cwd == os.path.realpath(os.path.expanduser("~")):
            return False  # its trust holds for one session only, so an answer before the start does not help
        trusted = _trusted_paths(account)
        root, shared = _project_root(cwd)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return False
    folders = [cwd]
    while folders[-1] != root and folders[-1] != os.path.dirname(folders[-1]):
        folders.append(os.path.dirname(folders[-1]))
    # macOS: another case or Unicode form of the name can be the same folder.
    form = (lambda p: unicodedata.normalize("NFC", p).casefold()) if sys.platform == "darwin" else (lambda p: p)
    return not {form(p) for p in folders + shared} & {form(p) for p in trusted}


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

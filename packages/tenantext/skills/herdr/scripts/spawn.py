#!/usr/bin/env python3
"""Start one new agent in the tab of its role. Does not send a task.

Usage: spawn.py --harness pi|claude --role coordinator|researcher|scout|worker|reviewer
                [--account 1|2|3] [--model NAME] [--thinking LEVEL] [--cwd PATH] [--interactive]
                [--strict] [--unattended] [--owner-word TEXT] [--handoff-file PATH] [--start-timeout SECONDS]
                [--dry-run]
                [-- <extra native arguments>]

Inputs
  --harness      the agent program: pi or claude. The harness agy is retired: spawn.py refuses it with exit 2
  --role         sets the tab, the focus and the access (read or write); see roles.json
  --account      claude only: start the program claude1, claude2 or claude3 in place of claude, with the login of that
                 account slot (docs/claude-accounts.md). Install them with
                 node packages/tenantext/claude-code/install-launcher.mjs --slots
  --model        pi: provider/model, or a model name that `pi --list-models` finds one time
                 claude: a model ID or an alias of the claude CLI (opus, claude-opus-5-5)
                 absent: the role models in force (below) or models.json must name one for the role and the
                 harness, else spawn.py starts no pane and exits with 2
  --thinking     off|minimal|low|medium|high|xhigh|max  (claude: low is the minimum)
                 absent: the role models in force give their level for the same harness and account (also with
                 an explicit model), else models.json supplies a level
                 when no model is named, else the harness chooses
  --interactive  the user works in this session: no task session result format. coordinator implies it
  --strict       apply hard tool limits: read roles cannot edit files, and a role with web
                 access gets only the MCP servers of the catalog (see SPAWN.md). Without it,
                 the role prompt gives an order of preference with fallbacks and removes no tool,
                 except the desktop tools of the computer-use module for read roles (SPAWN.md)
  --unattended   claude write roles only: allow edits in advance.
                 The auto mode decides each shell command.
  --owner-word   a later word of the owner for this task or this role (rule 10 of roles/coordinator.md): a task-role
                 pane whose inputs differ from the role models in force starts, and the output records the text
  --handoff-file coordinator only (handoff.py gives it): the handoff file of the new coordinator. Its record keeps the
                 path, and the section "Role models of the owner" of the file counts for the panes that it starts.
                 The section "Free review" with `State: on.` puts the free review on in the record
  --dry-run      print the resolved values and the command; create nothing

Role models: for a researcher, scout, worker or reviewer that a coordinator pane starts, the newest of these sources
gives the harness, account, model and thinking level (SPAWN.md, "Role set launch"): a role models line of the owner or
of herdr-role-set in the transcript of the coordinator (not in a fenced block or a block quote), the section "Role
models of the owner" of the handoff file in the record of the coordinator, and the Start notice record of its terminal.
Without --model they give the model. The check compares the exact model ID (no alias mapping; a Pi short name that
`pi --list-models` resolves to the same ID is the same). A reviewer passes with the inputs of a reviewer slot that
the role models in force name (`reviewer` or `reviewer2` to `reviewer4`); the slots of models.json give defaults only.
A slot whose model is not available is no match. While the free review of the calling coordinator is on
(free_review.py), a strict Pi reviewer with exactly the model and thinking level of its config passes too. Inputs
that differ, and a native model, provider, thinking or effort argument after -- (for Claude also --settings), start
nothing (exit 5) unless --owner-word is given. On Herdr 1 a line that another pane sends by a path other than ask.py counts like a line of the owner.

Placement and names are fixed; see LAYOUT.md. The name is <project>-<role>-<n>.
On the herdr-core backend (a pane of the Herdr app) the agent starts through `hc run`; see SPAWN.md.
Prints one JSON line. Exit codes: 0 ready | 2 bad input
  4 the agent stopped at a startup question | 1 start failed (the new pane is closed again)
  5 the inputs differ from the role models in force, nothing was started
"""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import _common  # noqa: E402
import free_review  # noqa: E402
from _common import (COORDINATOR_LABEL, STATE_DIR, agent_info, api, catalog_lines, clip, coordinator_link, core_local, core_screen, core_project, core_role, core_role_tab, ensure_layout, error_code, exit_codes, hc, herdr,  # noqa: E402
                     herdr_app_pane, live_agents, load_catalog, load_launch, make_name, mcp_servers, pane_label, panes, place_role_tab,
                     read_record, remove_record, require_backend, require_herdr_env, say_name, screen_tail, tabs, write_record)
from role_models_text import ACCOUNTS, EXTRA_SLOTS, NOTICE_PREFIXES, REVIEWER_SLOTS, ROLES_SECTION, slot_number  # noqa: E402

EXIT = exit_codes("spawn")
# herdr_spawn (herdr-watch) shows the last 2000 characters of stderr: the screen text at exit 4 and its header fit in them.
SCREEN_CHARS = 1500

THINKING = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
HARNESSES = ("pi", "claude")
# The retired harness: spawn.py refuses it, and models.json entries for it are skipped.
RETIRED_HARNESS = "agy"
SLOT_INSTALL = "node packages/tenantext/claude-code/install-launcher.mjs --slots"
CLAUDE_READ_TOOLS = ("Read Grep Glob Bash(rg:*) Bash(ls:*) Bash(cat:*) Bash(git log:*) "
                     "Bash(git diff:*) Bash(git show:*) Bash(git status:*) Bash(git grep:*)")
# Each agent can use this skill: read panes, prompt other agents, start agents.
CLAUDE_HERDR_TOOLS = (f"Skill Bash(python3 {HERE}/:*) Bash(herdr agent:*) "
                      "Bash(herdr pane neighbor:*) Bash(herdr pane get:*) Bash(herdr pane layout:*) "
                      "Bash(herdr tab list:*) Bash(herdr workspace list:*) Bash(herdr --skill) "
                      "Bash(jq:*) Bash(test:*) Bash(echo:*)")
# The desktop tools of the computer-use modules: the Pi extensions (Linux computer_use_linux_*, macOS
# computer_use_*) and the server of the Claude Code plugin.
PI_DESKTOP_TOOLS = "computer_use_*"
CLAUDE_DESKTOP_TOOLS = "mcp__plugin_computer-use-linux_computer-use-linux"


def fail(msg, code=EXIT["invalid"]):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def parse(argv):
    extra = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    opts = {"harness": None, "role": None, "account": None, "model": None, "thinking": None,
            "owner_word": None, "handoff_file": None, "cwd": os.getcwd(), "start_timeout": "60",
            "interactive": False, "strict": False, "unattended": False, "dry_run": False}
    i = 0
    while i < len(argv):
        if not argv[i].startswith("--"):
            fail(f"unknown argument '{argv[i]}'. Run spawn.py with no arguments for the usage.")
        key = argv[i][2:].replace("-", "_")
        if key not in opts:
            fail(f"unknown option '{argv[i]}'")
        if isinstance(opts[key], bool):
            opts[key] = True
            i += 1
        else:
            if i + 1 >= len(argv):
                fail(f"{argv[i]} needs a value")
            opts[key] = argv[i + 1]
            i += 2
    return opts, extra


def models_path():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-skill", "models.json")


def local_models(cfg):
    path = models_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeError) as exc:
        fail(f"{path}: {exc}")

    def check_object(value, allowed, location):
        if not isinstance(value, dict):
            fail(f"{path}: {location} must be an object")
        unknown = value.keys() - allowed
        if unknown:
            fail(f"{path}: {location} has unknown keys: {', '.join(sorted(unknown))}")

    def check_entry(entry, allowed, location):
        check_object(entry, allowed, location)
        for key, value in entry.items():
            if not isinstance(value, str) or not value.strip() or any(c in value for c in "\r\n"):
                fail(f"{path}: {location}.{key} must be a nonempty string without line breaks")
        if "thinking" in entry and entry["thinking"] not in THINKING:
            fail(f"{path}: {location}.thinking must be one of: {', '.join(THINKING)}")

    check_object(data, {"roles"}, "root")
    roles = data.get("roles", {})
    check_object(roles, set(cfg["roles"]), "roles")
    skipped = []
    for role, harnesses in roles.items():
        # A cell or a reviewer slot of the retired harness agy (an older servr can still write one) is skipped, so
        # that it does not break the spawns of the other harnesses.
        if isinstance(harnesses, dict):
            if RETIRED_HARNESS in harnesses:
                harnesses = roles[role] = {k: v for k, v in harnesses.items() if k != RETIRED_HARNESS}
                skipped.append(f"roles.{role}.{RETIRED_HARNESS}")
            slots = harnesses.get("slots")
            if isinstance(slots, dict):
                for n in [n for n, slot in slots.items()
                          if isinstance(slot, dict) and slot.get("harness") == RETIRED_HARNESS]:
                    del slots[n]
                    skipped.append(f"roles.{role}.slots.{n}")
        # Only the reviewer has slots (SPAWN.md, "Reviewer slots").
        check_object(harnesses, set(HARNESSES) | ({"slots"} if role == "reviewer" else set()), f"roles.{role}")
        for harness, entry in list(harnesses.items()):
            if harness != "slots":
                check_entry(entry, {"model", "thinking"}, f"roles.{role}.{harness}")
                continue
            check_object(entry, {str(n) for n in range(1, len(EXTRA_SLOTS) + 2)}, "roles.reviewer.slots")
            for n, slot in entry.items():
                location = f"roles.reviewer.slots.{n}"
                check_entry(slot, {"harness", "account", "model", "thinking"}, location)
                if slot.get("harness") not in HARNESSES or "model" not in slot:
                    fail(f"{path}: {location} needs a harness ({', '.join(HARNESSES)}) and a model")
                if "account" in slot and (slot["harness"] != "claude" or slot["account"] not in ACCOUNTS):
                    fail(f"{path}: {location}.account applies only to the harness claude and must be one of: "
                         f"{', '.join(ACCOUNTS)}")
    if skipped:
        print(f"note: {path}: skipped {', '.join(skipped)}: the harness agy is retired", file=sys.stderr)
    return roles


def local_default(cfg, role, harness, account):
    """The model and thinking level of models.json for `role`, `harness` and `account`: for the reviewer, slot 1 of
    `slots` when it names the same harness and account, else the entry of the harness."""
    entry = local_models(cfg).get(role, {})
    slot = entry.get("slots", {}).get("1")
    if slot and slot["harness"] == harness and slot.get("account") == account:
        return slot
    return entry.get(harness, {})


def model_message(r):
    if r["model"] is None:
        return "model: harness default"
    return f"model: {r['model']} (from {r['model_source']})"


def resolve(opts, cfg, *, lookup_timeout=None, in_force=None):
    roles = cfg["roles"]
    if opts["harness"] == RETIRED_HARNESS:
        fail("the harness agy is retired. Use --harness pi with a Gemini model (for example "
             "google-ai-ultra/gemini-4-neon) or --harness claude. No pane was started.")
    if opts["harness"] not in HARNESSES:
        fail(f"--harness must be one of: {', '.join(HARNESSES)}")
    if opts["role"] not in roles:
        fail(f"--role must be one of: {', '.join(roles)}")
    role = roles[opts["role"]]
    harness = opts["harness"]
    account = opts.get("account")
    if account is not None:
        if harness != "claude":
            fail("--account applies only to --harness claude")
        if account not in ACCOUNTS:
            fail(f"--account must be one of: {', '.join(ACCOUNTS)}")
        if not shutil.which(f"claude{account}"):
            fail(f"the program claude{account} is not on PATH. Install it with: {SLOT_INSTALL}. No pane was started.")
    # The role models in force (check_role_models) give the model and the thinking level before models.json, for the
    # same harness and account.
    same = in_force is not None and in_force["harness"] == harness and in_force.get("account") == account
    taken = same and opts["model"] is None
    defaults = ({} if opts["model"] is not None else in_force if taken
                else local_default(cfg, opts["role"], harness, account))
    model = opts["model"] if opts["model"] is not None else defaults.get("model")
    source = ("request" if opts["model"] is not None else f"role models, {in_force['kind']}" if taken
              else "models.json" if model else "harness default")
    thinking = (opts["thinking"] if opts["thinking"] is not None
                else in_force.get("thinking") if same else defaults.get("thinking"))
    if thinking is not None and thinking not in THINKING:
        fail(f"--thinking must be one of: {', '.join(THINKING)}")
    if harness == "claude" and thinking in ("off", "minimal"):
        thinking = "low"
    if model and harness == "pi":
        model = resolve_pi_model(model) if lookup_timeout is None else resolve_pi_model(model, timeout=lookup_timeout)
    primary = opts["interactive"] or role["session"] == "primary"
    out = {"harness": harness, "role": opts["role"], "model": model, "model_source": source, "thinking": thinking,
           "strict": bool(opts.get("strict")),
           "session": "primary" if primary else "subagent", "access": role["access"],
           "web": role["web"], "focus": role["focus"]}
    if account is not None:
        out["account"] = account
    return out


# ---------------------------------------------------------------------------
# The role models of the owner in force for the calling coordinator (SPAWN.md, "Role set launch"; rule 10 of
# roles/coordinator.md). A task-role pane that a coordinator starts must take these inputs unless --owner-word
# carries a later word of the owner.
# ---------------------------------------------------------------------------
TASK_ROLES = ("researcher", "scout", "worker", "reviewer")
# A line of a Markdown fence (``` or ~~~) and of a block quote: a role models line inside one does not count. A
# closing fence (CommonMark): at most three spaces, the character of the opening fence at least as often, then only
# spaces.
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
CLOSING_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})[ \t]*$")
QUOTE = re.compile(r" {0,3}>")
# The native arguments after -- that set the model, the provider or the thinking level of a harness (pi: --model,
# --models, --provider, --thinking; claude: --model, --fallback-model, --effort), in each
# spelling: one or two dashes, and `=value`. Claude also takes --settings (a file or JSON): its `env` can set
# CLAUDE_CODE_EFFORT_LEVEL, which wins over --effort, and its model routing.
NATIVE_MODEL_FLAGS = ("model", "models", "provider", "thinking", "effort", "fallback-model")
NATIVE_MODEL_FLAGS_OF = {"claude": NATIVE_MODEL_FLAGS + ("settings",)}
# A role models part names a role or a reviewer slot (reviewer2 to reviewer4; role_models_text.REVIEWER_SLOTS).
NOTICE_PART = re.compile(r"(researcher \(also scout\)|researcher|scout|worker|reviewer[2-4]?): (--harness .*?)"
                         r"(?=; (?:researcher|scout|worker|reviewer[2-4]?)\b|\.(?: |$))")
SECTION_LINE = re.compile(r"- (researcher|scout|worker|reviewer[2-4]?): `(--harness [^`]*)`$")
# The notice record of role_set.py (RESULT_FOLDER/NOTICE_RECORD): the Start notice of each coordinator address.
NOTICE_RECORD = os.path.join("role-set", "notice-last.json")
# Claude Code: the prompt sources of a message that a person typed or queued (no tool result, hook or SDK prompt).
OWNER_PROMPT_SOURCES = (None, "typed", "queued")
INPUT_FLAGS = {"--harness": "harness", "--account": "account", "--model": "model", "--thinking": "thinking"}


def parse_inputs(text):
    """The spawn.py inputs of one role from `--harness H [--account N] --model M [--thinking T]`, or None."""
    words = text.split()
    if len(words) % 2:
        return None
    out = {}
    for flag, value in zip(words[::2], words[1::2]):
        key = INPUT_FLAGS.get(flag)
        if key is None or key in out:
            return None
        out[key] = value
    if (out.get("harness") not in HARNESSES or not out.get("model") or out.get("thinking", "medium") not in THINKING
            or out.get("account", "1") not in ACCOUNTS):
        return None
    return out


def notice_roles(line):
    """The role inputs of a role models line, or None when one part does not parse."""
    roles = {}
    for m in NOTICE_PART.finditer(line):
        inputs = parse_inputs(m.group(2))
        if inputs is None:
            return None
        roles["researcher" if m.group(1).startswith("researcher") else m.group(1)] = inputs
    return roles or None


def section_roles(text):
    """The role inputs of the section ROLES_SECTION of a handoff file, or None."""
    roles, inside = {}, False
    for line in text.splitlines():
        if line.strip() == ROLES_SECTION:
            roles, inside = {}, True  # the last copy of the section counts
        elif inside and line.startswith("#"):
            inside = False
        elif inside and SECTION_LINE.match(line.strip()):
            m = SECTION_LINE.match(line.strip())
            inputs = parse_inputs(m.group(2))
            if inputs is not None:
                roles[m.group(1)] = inputs
    return roles or None


def owner_text(entry):
    """The text of a message of the owner or of herdr-role-set in a Claude Code or Pi transcript entry, else None.

    A tool result, a hook or command message, an SDK prompt, a compaction summary, a side chain, and a message of another agent pane
    (the `<hc from=...>` wrapper of herdr-core) give None. A paste of the owner (`<pasted_content>`) counts.
    """
    if not isinstance(entry, dict):
        return None
    if entry.get("type") == "user":  # Claude Code
        if (entry.get("isMeta") or entry.get("isSidechain") or "toolUseResult" in entry or entry.get("isCompactSummary")
                or entry.get("isVisibleInTranscriptOnly") or entry.get("promptSource") not in OWNER_PROMPT_SOURCES):
            return None
    elif entry.get("type") != "message":  # Pi
        return None
    text = user_message_text(entry.get("message"))
    if text is None:
        return None
    head = text.lstrip()
    return None if head.startswith("<") and not head.startswith("<pasted_content") else text


def user_message_text(msg):
    """The text of a user message with text and image parts only, else None."""
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return None
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(
            isinstance(b, dict) and b.get("type") in ("text", "image") for b in content):
        return "\n".join(b.get("text") or "" for b in content if b.get("type") == "text")
    return None


def handoff_source(path, when):
    """The role models of the section of the handoff file `path`, as a source, or None."""
    try:
        with open(path, encoding="utf-8") as f:
            roles = section_roles(f.read())
    except (OSError, UnicodeError):
        return None
    return {"kind": "handoff file", "where": path, "time": when, "roles": roles} if roles else None


def direct_lines(text):
    """The lines of a message outside a fenced code block and a block quote.

    A fence closes with the CommonMark rule (CLOSING_FENCE, the same character, at least the same length); a fence
    with no closing line runs to the end. A block quote is its lines that start with `>`: the next other line starts
    a separate block."""
    fence = None
    for line in text.splitlines():
        if fence:
            m = CLOSING_FENCE.match(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            continue
        m = FENCE.match(line)
        if m:
            fence = m.group(1)
        elif not QUOTE.match(line):
            yield line


def transcript_sources(path):
    """The role models sources of a Claude Code or Pi transcript, oldest first, or None when it cannot be read.

    Each line of a message of the owner or of herdr-role-set that starts with a role models prefix, outside a fenced
    code block and a block quote, gives one source. An entry with no time takes the time of the source before it.
    """
    found, when = [], None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, raw in enumerate(f, 1):
                if "[Herdr app " not in raw:
                    continue
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                when = (_common._entry_epoch(entry) if isinstance(entry, dict) else None) or when
                for line in direct_lines(owner_text(entry) or ""):
                    prefix = next((p for p in NOTICE_PREFIXES if line.startswith(p + " ")), None)
                    roles = notice_roles(line) if prefix else None
                    if roles:
                        found.append({"kind": f"{prefix} line", "where": f"{path}:{n}", "time": when, "roles": roles})
    except OSError:
        return None
    return found


def claude_ancestor_transcript():
    """The transcript of the Claude Code process that runs this script: ~/.claude/sessions/<pid>.json of an ancestor."""
    pid, seen = os.getppid(), set()
    while isinstance(pid, int) and pid > 1 and pid not in seen:
        seen.add(pid)
        sid = _common.claude_core_session(pid)
        if sid:
            return _common.session_file({"agent_session": {"kind": "id", "value": sid}})
        pid = _common.parent_pid(pid)
    return None


def pi_env_transcript():
    """The session file that the bash tool of Pi (PI_SESSION_FILE) or herdr_spawn names, when it is a Pi session file."""
    path = os.environ.get("PI_SESSION_FILE") or ""
    return path if os.path.isabs(path) and os.path.isfile(path) and _common._header(path) else None


def caller_transcript(info, harness):
    """The transcript of the caller pane: the path that Herdr gives (as ask.py reads it), else the session of the
    calling process. None when no file is found."""
    path = _common.session_file(info)
    if not path and harness in _common.PI_AGENTS:
        path = _common.saved_pi_session(info) or pi_env_transcript()
    if not path and harness == "claude":
        path = claude_ancestor_transcript()
    return path


def notice_record_source(address, terminal):
    """The Start notice of role_set.py for the caller terminal, from its notice record, or None.

    The entry counts when its terminal pid is the pid of the caller terminal, its coordinator pid is an ancestor
    of this process and it is not older than the terminal.
    """
    path = os.path.join(STATE_DIR, NOTICE_RECORD)
    try:
        with open(path, encoding="utf-8") as f:
            entry = (json.load(f) or {}).get(address)
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(entry, dict) or not isinstance(entry.get("value"), str):
        return None
    when, started = entry.get("time"), (terminal or {}).get("created_ms")
    if (entry.get("tpid") != (terminal or {}).get("pid") or not _common.descends_from(entry.get("pid"))
            or not isinstance(when, (int, float)) or (isinstance(started, (int, float)) and when < started / 1000 - 2)):
        return None
    roles = value_roles(entry["value"])
    return {"kind": "Start notice record", "where": f"{path} ({address})", "time": when, "roles": roles} if roles else None


def value_roles(value):
    """The role inputs of a notice record value `<role>:<harness>:<model>[:<thinking>],...`, or None.

    The role can be a reviewer slot (reviewer2 to reviewer4), and the harness claude1, claude2 or claude3 (claude with that
    account), as in the `roles=` value of handoff.py."""
    roles = {}
    for part in value.split(","):
        fields = part.split(":")
        if len(fields) not in (3, 4) or fields[0] not in TASK_ROLES + EXTRA_SLOTS:
            return None
        account = fields[1][len("claude"):] if fields[1] in [f"claude{n}" for n in ACCOUNTS] else None
        inputs = parse_inputs(f"--harness {'claude' if account else fields[1]}" + (f" --account {account}" if account else "")
                              + f" --model {fields[2]}" + (f" --thinking {fields[3]}" if len(fields) == 4 else ""))
        if inputs is None:
            return None
        roles[fields[0]] = inputs
    return roles or None


def newest_source(sources):
    """The newest role models source by time, or None. A source with no time counts as the oldest; on equal times
    the later in the list wins."""
    sources = [s for s in sources if s]
    sources.sort(key=lambda s: s["time"] if isinstance(s.get("time"), (int, float)) else 0)  # stable: list order
    return sources[-1] if sources else None


def caller_coordinator(app):
    """(record, agent info, address, terminal) of the calling pane when it is a coordinator pane, else None.

    A coordinator pane has a coordinator record of init.py or spawn.py (on herdr-core: core_record)."""
    if app:
        record = _common.core_record(app)
        if not record or record.get("role") != "coordinator":
            return None
        return record, _common.core_info(app), app.get("address"), app
    me = os.environ.get("HERDR_PANE_ID")
    record = read_record(me) if me else None
    if not record or record.get("pane_id") != me or record.get("role") != "coordinator":
        return None
    return record, dict(agent_info(me) or {}, pane_id=me), me, None


def role_models_in_force(app):
    """The newest role models source of the calling coordinator session, or None (no check).

    The sources: the role models lines of the owner and of herdr-role-set in the transcript of the caller, the section of the handoff file in the record of the caller (handoff.py gives it to spawn.py as
    --handoff-file), and the Start notice record of the caller terminal. The newest by time wins.
    """
    caller = caller_coordinator(app)
    if caller is None:
        return None
    record, info, address, terminal = caller
    harness = info.get("agent") or record.get("harness")
    harness = "pi" if harness == "pi-bolt" else harness
    path = caller_transcript(info, harness)
    sources = (transcript_sources(path) if path else None) or []
    if record.get("handoff_file"):
        sources.append(handoff_source(record["handoff_file"], record.get("created_at_epoch")))
    if terminal:
        sources.append(notice_record_source(address, terminal))
    return newest_source(sources)


def role_inputs(source, role):
    """The inputs of `role` in a role models source; the researcher choice also applies to the scout."""
    roles = source["roles"]
    inputs = roles.get(role) or (roles.get("researcher") if role == "scout" else None)
    return dict(inputs, kind=source["kind"]) if inputs else None


def shown_inputs(i):
    return (f"--harness {i['harness']}" + (f" --account {i['account']}" if i.get("account") else "")
            + (f" --model {i['model']}" if i.get("model") else "") + (f" --thinking {i['thinking']}" if i.get("thinking") else ""))


def effective(r):
    """(harness, account, model, thinking) of a resolved launch."""
    return r["harness"], r.get("account"), r["model"], r["thinking"]


def native_model_args(extra, harness=None):
    """The native arguments after -- that set the model, the provider or the thinking level of `harness`
    (NATIVE_MODEL_FLAGS, NATIVE_MODEL_FLAGS_OF)."""
    flags = NATIVE_MODEL_FLAGS_OF.get(harness, NATIVE_MODEL_FLAGS)
    return [x for x in extra if x.startswith("-") and x.lstrip("-").split("=", 1)[0] in flags]


def refuse_role_models(source, choices, opts, native=()):
    """Refuse the request (exit role_models). `choices` holds the (slot number or None, inputs) in force for the role."""
    asked = {"harness": opts["harness"], "account": opts.get("account"), "model": opts["model"], "thinking": opts["thinking"]}
    given = (f"the native arguments after -- set {' '.join(native)}" if native
             else f"this request gives `{shown_inputs(asked)}`")
    named = " or ".join((f"reviewer slot {n} " if n else f"{opts['role']} ") + f"`{shown_inputs(i)}`" for n, i in choices)
    print(f"error: the role models in force give the {named} (source: {source['kind']}, {source['where']}); {given}. "
          "Start the pane with these exact inputs (the same model ID, no alias), or leave --model and --thinking out, "
          "or pass --owner-word \"<the later word of the owner>\" when the owner chose other inputs for this task or "
          "role. No pane was started.", file=sys.stderr)
    sys.exit(EXIT["role_models"])


def role_choices(source, role):
    """The choices in force for `role` in a role models source, as [(slot number or None, inputs with kind)].

    For the reviewer: each reviewer slot 1 to 4 that the source names, slot 1 first. Only the source decides: the
    slots of models.json give defaults only (SPAWN.md, "Reviewer slots"). For another role: its inputs, if named."""
    if role != "reviewer":
        inputs = role_inputs(source, role)
        return [(None, inputs)] if inputs else []
    return [(slot_number(k), dict(source["roles"][k], kind=source["kind"])) for k in REVIEWER_SLOTS if k in source["roles"]]


def same_launch(opts, cfg, inputs):
    """The resolved launch of the request when it gives the same harness, account, model and thinking level as
    `inputs` (missing values come from `inputs`), else None."""
    if inputs["harness"] != opts["harness"] or inputs.get("account") != opts.get("account"):
        return None
    r = resolve(opts, cfg, in_force=inputs)
    # The same text needs no second lookup (`pi --list-models`); other text is compared after resolution.
    if (opts["model"] or inputs["model"], opts["thinking"] or inputs.get("thinking")) != (inputs["model"], inputs.get("thinking")):
        theirs = slot_launch(opts, cfg, inputs)
        if theirs is None or effective(r) != effective(theirs):
            return None
    return r


def slot_launch(opts, cfg, inputs):
    """The resolved launch of the role models `inputs`, or None when the lookup refuses them (exit 2, for example a
    model that the list no longer has): such a slot is no match, and the check goes on to the next slot."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            return resolve(dict(opts, model=inputs["model"], thinking=inputs.get("thinking")), cfg)
    except SystemExit as exc:
        if exc.code == EXIT["invalid"]:
            return None
        sys.stderr.write(err.getvalue())
        raise


def free_review_launch(opts, cfg, app):
    """The resolved launch of the free reviewer, or None: a strict Pi reviewer with exactly the model and thinking level
    of the free review config (free_review.py), while the free review is on for the calling coordinator."""
    if opts["role"] != "reviewer" or opts["harness"] != "pi" or opts.get("account") or not opts.get("strict"):
        return None
    config, _ = free_review.read_config()
    if config is None or (opts["model"], opts["thinking"]) != (config["model"], config["thinking"]):
        return None
    caller = caller_coordinator(app)
    if caller is None or not free_review.state_on(caller[0], caller[2], caller[3], bind=not opts.get("dry_run")):
        return None
    return resolve(opts, cfg)


def check_role_models(opts, cfg, app, extra=()):
    """Resolve the launch with the role models in force and refuse inputs that differ (exit role_models).

    A native argument after -- that sets the model, the provider or the thinking level is refused too (for Claude
    also --settings). A reviewer passes when its inputs match a reviewer slot 1 to 4 that the source in force names
    (role_choices); without --model the first slot with the same harness and account gives the model. A source that
    names no choice for the role gives no check.

    Returns (resolved launch, the role_models field of the output or None)."""
    owner_word = opts.get("owner_word")
    if owner_word is not None and not owner_word.strip():
        fail("--owner-word needs the text of the later word of the owner")
    source = role_models_in_force(app) if opts["role"] in TASK_ROLES and opts["harness"] in HARNESSES else None
    choices = role_choices(source, opts["role"]) if source else []
    if not choices:
        return resolve(opts, cfg), None
    first = choices[0][1]
    field = {"source": source["kind"], "where": source["where"], "inputs": shown_inputs(first)}
    native = native_model_args(extra, opts["harness"])
    if owner_word:
        field = dict(field, native_args=native) if native else field
        return resolve(opts, cfg, in_force=first), dict(field, check="owner word", owner_word=owner_word.strip())
    if native:
        refuse_role_models(source, choices, opts, native)
    for n, inputs in choices:
        r = same_launch(opts, cfg, inputs)
        if r is not None:
            return r, dict(field, inputs=shown_inputs(inputs), check="same", **({"slot": n} if n else {}))
    r = free_review_launch(opts, cfg, app)
    if r is not None:
        return r, dict(field, inputs=shown_inputs(opts), check="free review")
    refuse_role_models(source, choices, opts)


def program(r):
    """The program that starts the agent: claude1, claude2 or claude3 for an account, else the harness."""
    return f"claude{r['account']}" if r.get("account") else r["harness"]


# The switch of the recall compressor of the OpenViking memory plugin. A task session has a task file and
# needs no compressed recall block, so it gets `off`; a primary session keeps the default of its harness.
RECALL_COMPRESS_VARIABLE = "OPENVIKING_RECALL_COMPRESS"


def session_env(r):
    """The environment of the session: the compressor switch for a task session, else {}."""
    return {} if r["session"] == "primary" else {RECALL_COMPRESS_VARIABLE: "off"}


def session_env_command(r):
    """The shell line for the new pane that exports the variables of a task session, or None for a primary one."""
    env = session_env(r)
    if not env:
        return None
    return "export " + " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())


def pi_executable():
    executable = load_launch({}).get("pi_executable", "pi")
    if executable != "pi" and (not os.path.isabs(executable)
                              or any(ord(c) < 32 or ord(c) == 127 for c in executable)
                              or not os.path.isfile(executable) or not os.access(executable, os.X_OK)):
        fail("launch.pi_executable must be an absolute executable file path")
    return executable


def prepare_pi_launcher(pane, executable, project=False, harness="pi", account=False):
    if executable == "pi" and not project:
        return
    # Right after a new pane opens, its shell can still be busy (for example two foreground processes while
    # .bashrc runs). Wait, about 20 seconds at most, until the pane is at one foreground process; a failed
    # call may also retry. One foreground process ends the wait at once, a POSIX shell or not.
    for attempt in range(40):
        if attempt:
            time.sleep(0.5)
        code, data, raw = herdr("pane", "process-info", "--pane", pane)
        try:
            processes = data["result"]["process_info"]["foreground_processes"]
            supported = len(processes) == 1 and processes[0]["name"] in ("bash", "zsh", "sh", "dash", "ksh")
        except (TypeError, KeyError):
            processes, supported = None, False
        if code == 0 and isinstance(processes, list) and len(processes) == 1:
            break
    if code != 0 or not supported:
        if project and executable in HARNESSES:
            print("credsync: pane shell cannot install the wrapper; starting unchanged; use a POSIX shell", file=sys.stderr)
            return
        if account:
            raise RuntimeError(f"the launcher {executable} requires a new pane at a POSIX shell prompt")
        raise RuntimeError("custom Pi launcher requires a new pane at a POSIX shell prompt")
    # Herdr keeps its Pi lifecycle detection; only this new shell gets the wrapper.
    target = shlex.quote(executable)
    if project:
        wrapper = os.path.join(HERE, "credsync-launch.sh")
        target = f'/bin/sh {shlex.quote(wrapper)} {target}'
    command = f'{harness}() {{ {target} "$@"; }}'
    code, data, raw = herdr("pane", "run", pane, command)
    if code != 0 or error_code(data):
        if project and executable in HARNESSES:
            print("credsync: pane wrapper setup failed; starting unchanged; check the pane shell", file=sys.stderr)
            return
        if account:
            raise RuntimeError(f"could not configure the launcher {executable} in the new pane")
        raise RuntimeError("could not configure the custom Pi launcher in the new pane")


def resolve_pi_model(asked, timeout=60):
    """Accept provider/model, a model ID, or the last part of a model ID.

    The list of pi is the authority. No model name is stored in this skill.
    """
    key = asked.split("/")[-1]
    executable = pi_executable()
    try:
        out = subprocess.run([executable, "--list-models", key], capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        fail(f"could not run `{executable} --list-models`", EXIT["failed"])
    rows = [l.split()[:2] for l in out.splitlines()[1:] if len(l.split()) >= 2]
    full = [f"{p}/{m}" for p, m in rows]
    low = asked.lower()
    hits = [f for f in full if f.lower() == low]
    if not hits:
        hits = [f"{p}/{m}" for p, m in rows if m.lower() == low or m.lower().split("/")[-1] == low]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        near = ", ".join(full[:8]) or "none"
        fail(f"pi lists no model '{asked}'. Near matches: {near}. Give provider/model.")
    fail(f"the model '{asked}' is ambiguous. Give one of: {', '.join(hits)}")


def render_methods(text, resources, role=None):
    """Render method lists and collect absent entries from lists and group pointers."""
    absent_all = []
    groups = re.findall(r"\{methods:([a-z]+)\}", text) + re.findall(r"--group ([a-z]+)\b", text)
    for group in dict.fromkeys(groups):
        lines, absent = catalog_lines(resources, group, role)
        absent_all += absent
        text = text.replace("{methods:" + group + "}", "\n".join(lines))
    if absent_all:
        text = text.replace("{absent}", "Not found on this machine when you started: " + ", ".join(absent_all)
                            + ". Try one of them only if the task asks for it.")
    else:
        text = text.replace("{absent}\n\n", "").replace("{absent}", "")
    return text.replace("{resources_command}", f"python3 {HERE}/resources.py")


def system_prompt(r, cfg=None):
    text = open(os.path.join(SKILL, "roles", r["role"] + ".md"), encoding="utf-8").read().strip()
    text = render_methods(text, load_catalog(), r["role"])
    if r.get("strict"):
        text += ("\n\n## Strict launch\n\nThis session has hard tool limits. "
                 "Tools that the limits remove are not available. Report a blocker if the task needs one.")
    if r["session"] == "primary":
        if r["role"] != "coordinator":
            text += ("\n\nYou are a primary session. The user talks to you directly. "
                     "Do the work and answer in the normal way. Do not use a task session result format.")
    else:
        text += "\n\n" + open(os.path.join(SKILL, "roles", "contract.md"), encoding="utf-8").read().strip()
    return text


def native_args(r, cfg, unattended, name, write=True):
    """Build the harness arguments.

    Default: no tool is removed, except the desktop tools of the computer-use module for read
    roles. The role prompt gives the order of preference.
    With strict: read roles lose the edit tools, and a role with web access gets only
    the MCP servers of the catalog. The catalog ships no MCP server; the machine file adds one.
    """
    resources = load_catalog()
    paths = load_launch(cfg)
    sub = r["session"] == "subagent"
    strict = r.get("strict")
    if r["harness"] == "pi":
        a = []
        if r["model"]:
            provider, mid = r["model"].split("/", 1)
            a += ["--provider", provider, "--model", mid]
        if r["thinking"]:
            a += ["--thinking", r["thinking"]]
        excluded = [PI_DESKTOP_TOOLS] if r["access"] == "read" else []
        if strict:
            a += ["--no-skills", "--skill", SKILL, "--no-prompt-templates"]
            if r["access"] == "read":
                excluded = ["edit", "write", *excluded]
            if r["web"] and paths.get("pi_mcp_config_strict"):
                a += ["--mcp-config", paths["pi_mcp_config_strict"]]
        if excluded:
            a += ["--exclude-tools", ",".join(excluded)]
    else:
        a = []
        if r["model"]:
            a += ["--model", r["model"]]
        if r["thinking"]:
            a += ["--effort", r["thinking"]]
        # The auto mode decides on most commands itself, so the agent does not stop on each one.
        a += ["--permission-mode", "auto"]
        # Allowed tools add to the permission settings of the user. They remove nothing.
        allowed = [CLAUDE_HERDR_TOOLS] if sub else []
        if sub and r["access"] == "read":
            allowed.append(CLAUDE_READ_TOOLS)
        disallowed = [CLAUDE_DESKTOP_TOOLS] if r["access"] == "read" else []
        if strict and r["access"] == "read":
            disallowed = ["Edit Write NotebookEdit" + (" WebSearch WebFetch" if r["web"] else ""), *disallowed]
        if disallowed:
            a += ["--disallowedTools", " ".join(disallowed)]
        if sub and r["access"] == "write" and unattended:
            allowed.append("Read Write Edit Grep Glob")
        servers = mcp_servers(resources) if r["web"] else {}
        if servers or (strict and r["web"]):
            # The MCP servers and their tool names come from the catalog. With no mcp entry, strict gives no server.
            mcp_file = os.path.join(STATE_DIR, "mcp", f"{name}.json")
            if write:
                os.makedirs(os.path.dirname(mcp_file), mode=0o700, exist_ok=True)
                with open(mcp_file, "w", encoding="utf-8") as f:
                    mcp_servers_config = {}
                    for server, settings in servers.items():
                        entry = {"type": "http", "url": settings["url"]}
                        if "headers_helper" in settings:
                            entry["headersHelper"] = settings["headers_helper"]
                        mcp_servers_config[server] = entry
                    json.dump({"mcpServers": mcp_servers_config}, f)
            a += ["--mcp-config", mcp_file]
            if strict:
                a += ["--strict-mcp-config"]
            allowed += [f"mcp__{n}" for n in servers]
        if allowed:
            a += ["--allowedTools", " ".join(allowed)]
    prompt_file = write_prompt(r, cfg, name, write)
    a += ["--append-system-prompt" if r["harness"] == "pi" else "--append-system-prompt-file", prompt_file]
    return a


def prompt_path(name):
    return os.path.join(STATE_DIR, "prompts", f"{name}.md")


def write_prompt(r, cfg, name, write):
    """Write the role prompt file of the agent and return its path. Herdr refuses arguments with line breaks."""
    prompt_file = prompt_path(name)
    if write:
        os.makedirs(os.path.dirname(prompt_file), mode=0o700, exist_ok=True)
        with open(prompt_file, "w", encoding="utf-8") as f:
            f.write(system_prompt(r, cfg) + "\n")
    return prompt_file


def print_screen(read, command):
    """Print the screen of a new pane that waits at a startup question on stderr, as the last text of spawn.py.

    `read` returns the text; a read that fails gives its error as the text. The header names the read command.
    """
    try:
        text = (read() or "").strip()
    except Exception as exc:  # the exit code stays 4 when the read fails
        text = f"(the screen read failed: {exc})"
    print(f"--- screen of the new pane (`{command}`) ---", file=sys.stderr)
    print(clip(text, SCREEN_CHARS) if text else "(no screen text)", file=sys.stderr)


def require_model(r):
    """Exit 2 when the launch has no model."""
    if not r["model"]:
        fail(f"no model for the role {r['role']} and the harness {r['harness']}. Name one with --model <name>, "
             f"or add roles.{r['role']}.{r['harness']}.model to {models_path()} (models.example.json shows the shape). "
             "No pane was started.")


def split_direction(rect):
    # A terminal cell is about twice as high as it is wide.
    return "right" if rect["width"] > 2.2 * rect["height"] else "down"


def tab_rects(pane_id):
    code, data, raw = herdr("pane", "layout", "--pane", pane_id)
    try:
        return {p["pane_id"]: p["rect"] for p in data["result"]["layout"]["panes"]}
    except (TypeError, KeyError):
        return {}


def is_free_shell(pane):
    """A pane that spawn.py made, whose agent is gone, and that shows a shell prompt."""
    if pane.get("agent") or not read_record(pane["pane_id"]):
        return False
    code, data, raw = herdr("pane", "process-info", "--pane", pane["pane_id"])
    try:
        procs = data["result"]["process_info"]["foreground_processes"]
        return len(procs) == 1 and procs[0]["name"] in ("bash", "zsh", "fish", "sh")
    except (TypeError, KeyError):
        return False


def place(r, me, cwd):
    """Return (pane_id, how). Creates the tab or the split. See LAYOUT.md."""
    ws, role = me["workspace_id"], r["role"]
    role_tab = next((t for t in tabs(ws) if t.get("label") == role), None)

    if role_tab is None:
        code, data, raw = herdr("tab", "create", "--workspace", ws, "--cwd", cwd, "--label", role, "--no-focus")
        if code != 0 or not data or error_code(data):
            fail(f"could not create the tab '{role}': {raw[:300]}", EXIT["failed"])
        place_role_tab(ws, data["result"]["tab"]["tab_id"], role)
        return data["result"]["root_pane"]["pane_id"], f"new tab '{role}'"

    in_tab = [p for p in panes(ws) if p["tab_id"] == role_tab["tab_id"]]
    if role == "coordinator":
        # A handoff: the next coordinator goes below the active coordinator.
        if me["tab_id"] == role_tab["tab_id"]:
            target = me["pane_id"]
        else:
            named = [(a.get("name") or "", a["pane_id"]) for a in live_agents()
                     if a["pane_id"] in {p["pane_id"] for p in in_tab}]
            target = sorted(named)[-1][1] if named else in_tab[-1]["pane_id"]
        direction = "down"
    else:
        free = next((p for p in in_tab if is_free_shell(p)), None)
        if free:
            herdr("pane", "run", free["pane_id"], f"cd {json.dumps(cwd)} && clear")
            time.sleep(1)
            return free["pane_id"], f"free pane in tab '{role}'"
        rects = tab_rects(in_tab[0]["pane_id"])
        target = max(rects, key=lambda k: rects[k]["width"] * rects[k]["height"]) if rects else in_tab[-1]["pane_id"]
        direction = split_direction(rects[target]) if rects else "down"
    code, data, raw = herdr("pane", "split", "--pane", target, "--direction", direction, "--cwd", cwd, "--no-focus")
    if code != 0 or not data or error_code(data):
        fail(f"could not split pane {target}: {raw[:300]}", EXIT["failed"])
    return data["result"]["pane"]["pane_id"], f"split {direction} of {target} in tab '{role}'"


def main():
    found = require_backend("spawn", core=True)
    app = None
    if found["backend"] == "core":
        app = herdr_app_pane(found)
        if not app:
            print(f"error: the herdr-core terminal {found['terminal']} is no pane of the Herdr app (no herdr.space or "
                  "herdr.tab label), so spawn.py has no space for the agent. Nothing was done.", file=sys.stderr)
            sys.exit(_common.CONTRACT["backend"]["refusal_exit"]["spawn"])
    if len(sys.argv) == 1:
        sys.exit(__doc__)
    opts, extra = parse(sys.argv[1:])
    with open(os.path.join(SKILL, "roles.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    if opts["handoff_file"] is not None:
        if opts["role"] != "coordinator":
            fail("--handoff-file applies only to --role coordinator")
        if not os.path.isfile(opts["handoff_file"]):
            fail(f"--handoff-file: no file {opts['handoff_file']}")
    r, role_models = check_role_models(opts, cfg, app, extra)
    if not os.path.isdir(opts["cwd"]):
        fail(f"cwd is not a directory: {opts['cwd']}")
    cwd = os.path.realpath(opts["cwd"])
    if opts["unattended"] and not (r["harness"] == "claude" and r["access"] == "write"):
        fail("--unattended applies only to claude with a write role")

    if role_models:
        r["role_models"] = role_models  # the launch output and the pane record name the role models in force
    if opts["handoff_file"] is not None:
        r["handoff_file"] = os.path.realpath(opts["handoff_file"])  # the record of the new coordinator keeps it
        with open(opts["handoff_file"], encoding="utf-8", errors="replace") as f:
            if free_review.section_on(f.read()):
                r["free_review"] = free_review.carried()  # the successor gets the free review on (both backends)
    if app:
        return spawn_in_app(app, r, cfg, opts, extra, cwd)
    require_herdr_env()
    me = ensure_layout(quiet=False) if not opts["dry_run"] else ensure_layout_readonly()
    if not me:
        fail("could not read your pane from Herdr", EXIT["failed"])
    name = make_name(me["workspace"], r["role"], live_agents())
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name):
        fail(f"could not build a valid name from the workspace label: {name}", EXIT["failed"])
    label = pane_label(name, program(r), r["model"], r["thinking"])
    # The check of the model follows the catalog check of native_args, so a bad catalog keeps its own error.
    executable, args, _ = build_command(r, cfg, name, cwd, unattended=opts["unattended"], extra=extra,
                                        write=bool(r["model"]) and not opts["dry_run"])
    shown = [x if len(x) < 100 else x[:60].replace("\n", " ") + f"... ({len(x)} chars)" for x in args]
    summary = dict(r, name=name, say=say_name(name), pane_label=label, tab=r["role"], cwd=cwd, workspace=me["workspace"],
                   executable=executable, session_env=session_env(r))

    print(model_message(r), file=sys.stderr)
    if opts["dry_run"]:
        print(json.dumps(dict(summary, dry_run=True, command=[executable] + shown)))
        return

    pane, how = place(r, me, cwd)
    herdr("pane", "rename", pane, label)
    write_record(pane, dict(summary, pane_id=pane, owner_pane_id=me["pane_id"],
                            workspace_id=me["workspace_id"], created_at_epoch=time.time()))

    time.sleep(1)  # let the shell reach its prompt
    # The shell of the pane exports the variables of a task session, so the agent that the `pi` function starts
    # inherits them; `herdr agent start` has no option for the environment.
    command = session_env_command(r)
    if command is not None:
        code, data, raw = herdr("pane", "run", pane, command)
        if code != 0 or error_code(data):
            herdr("pane", "close", pane)
            remove_record(pane)
            fail("could not set the session environment in the new pane", EXIT["failed"])
    project = os.path.isfile(os.path.join(cwd, ".credsync.json"))
    # `herdr agent start` runs the program of its kind (claude). A shell function in the new pane makes it claude1,
    # claude2 or claude3; claude<N> starts `claude` from PATH, so the function does not call itself.
    if r["harness"] == "pi" or project or r.get("account"):
        try:
            prepare_pi_launcher(pane, executable, project=project, harness=r["harness"], account=bool(r.get("account")))
        except RuntimeError as exc:
            herdr("pane", "close", pane)
            remove_record(pane)
            fail(str(exc), EXIT["failed"])
    code, data, raw = herdr("agent", "start", name, "--kind", r["harness"], "--pane", pane,
                            "--timeout", str(int(opts["start_timeout"]) * 1000), "--", *args,
                            timeout=int(opts["start_timeout"]) + 30)
    err = error_code(data)
    if err == "agent_not_ready":
        recorded = set_agent_meta(pane, r)
        print(json.dumps(dict(summary, pane_id=pane, placement=how, status="blocked", meta_recorded=recorded)))
        print("The agent stopped at a startup question (for example folder trust). "
              f"Read it with `herdr agent read {pane} --source visible`, show it to the user, and wait for the decision.",
              file=sys.stderr)
        print_screen(lambda: screen_tail(pane, 40), f"herdr agent read {pane} --source visible")
        sys.exit(EXIT["startup_question"])
    if code != 0 or err or not data:
        herdr("pane", "close", pane)
        remove_record(pane)
        fail(f"agent start failed and the new pane was closed: {raw[:400]}", EXIT["failed"])
    a = data["result"]["agent"]
    recorded = set_agent_meta(pane, r)
    out = dict(summary, pane_id=pane, placement=how, status=a.get("agent_status"),
               transcript=(a.get("agent_session") or {}).get("value"), meta_recorded=recorded)
    print(json.dumps(out))


# ---------------------------------------------------------------------------
# The Herdr app (herdr-app): its panes are herdr-core terminals, and `hc` is the API.
# ---------------------------------------------------------------------------
APP_READY = ("idle", "done")


def app_tab(me, role):
    """The herdr.tab label of the new terminal and the placement text (core_role_tab)."""
    tab = core_role_tab(me["labels"], role)
    return tab, "the tab of the caller" if role == "coordinator" else f"the tab of the role '{role}'"


def launch_argv(r, executable, args, cwd):
    """The env, launcher and harness arguments that start an agent in a shell."""
    setup = [f"{k}={v}" for k, v in session_env(r).items()]
    launcher = [executable]
    if cwd and os.path.isfile(os.path.join(cwd, ".credsync.json")):
        launcher = ["/bin/sh", os.path.join(HERE, "credsync-launch.sh"), executable]
    return ["env", *setup, *launcher, *args]


def build_command(r, cfg, name, cwd, *, unattended=False, extra=(), write=True):
    """Build (executable, args, argv) for a resolved agent launch.

    The check of the model follows the catalog check of native_args, so a bad catalog keeps its own error.
    `argv` is the `env ... <launcher> <args>` vector shared by spawn.py and role_set.py.
    """
    args = native_args(r, cfg, unattended, name, write=write) + list(extra)
    require_model(r)
    executable = pi_executable() if r["harness"] == "pi" else program(r)
    return executable, args, launch_argv(r, executable, args, cwd)


def app_command(r, executable, args, cwd):
    """The program of the new terminal.

    herdr-core gives a new terminal its own environment, not the environment of the caller. An interactive
    shell of the user loads the same PATH and variables as a pane that the user opens by hand; then `env`
    sets the variables of a task session and starts the agent.
    """
    shell = os.environ.get("SHELL") or "/bin/sh"
    return [shell, "-ic", 'exec "$@"', shell, *launch_argv(r, executable, args, cwd)]


def app_wait(address, seconds):
    """Wait for the first status of the agent. Return its state, "exited", or None after the timeout."""
    end = time.time() + seconds
    while True:
        code, data, raw = hc("get", address, "--json", timeout=20)
        data = data if isinstance(data, dict) else {}
        if (code == 0 and data.get("state") not in (None, "live")) or _common.core_error_kind(data) == "not_found":
            return "exited"
        state = (data.get("status") or {}).get("state") if code == 0 else None
        if state in APP_READY or state == "blocked":
            return state
        if time.time() >= end:
            return state
        time.sleep(1)


def spawn_in_app(me, r, cfg, opts, extra, cwd):
    """Start the agent as a herdr-core terminal with the labels of the space and the tab."""
    code, data, raw = hc("ls", "--json", timeout=20)
    if code != 0 or not isinstance(data, dict):
        fail(f"could not list the herdr-core terminals: {raw[:300]}", EXIT["failed"])
    project = core_project(me)
    # Only the terminals of this machine: `hc ls` also lists other machines, whose names are not ours.
    local = [t for t in data.get("terminals") or [] if isinstance(t, dict) and core_local(t.get("address"))]
    handoff = r["role"] == "coordinator" and core_role(me) == "coordinator"
    if handoff:
        # A handoff: the first coordinator of a space has no terminal name (the core has no rename), so it
        # counts as number 1 and the new coordinator gets 2 or higher.
        local = local + [{"name": make_name(project, "coordinator", [])}]
    name = make_name(project, r["role"], local)
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name):
        fail(f"could not build a valid name from the place of the pane: {name}", EXIT["failed"])
    executable, args, _ = build_command(r, cfg, name, cwd, unattended=opts["unattended"], extra=extra,
                                        write=bool(r["model"]) and not opts["dry_run"])
    tab, how = app_tab(me, r["role"])
    summary = dict(r, name=name, say=say_name(name), pane_label=pane_label(name, program(r), r["model"], r["thinking"]),
                   tab=r["role"],
                   cwd=cwd, workspace=project, executable=executable, session_env=session_env(r), backend="herdr-core")
    command = app_command(r, executable, args, cwd)
    labels = {"herdr.space": me["labels"]["herdr.space"], "herdr.tab": tab, "herdr.seen": "0", "skill.role": r["role"]}
    if r["role"] != "coordinator":
        # The Herdr app names a NEW tab after this label and never renames a tab that exists (LAYOUT.md).
        labels["herdr.tab.name"] = r["role"]
    if handoff:
        # The Herdr app puts the pane of the new coordinator below the pane of its parent, the caller (LAYOUT.md).
        labels["herdr.split"] = "down"
    elif r["role"] != "coordinator":
        # The Herdr app splits the largest pane of the role tab, the same rule as `place` on Herdr 1 (LAYOUT.md).
        labels["herdr.split"] = "auto"
    if r["role"] != "coordinator":
        # The coordinator of the new pane, for display only (LAYOUT.md): a coordinator caller gives its own
        # address, another caller its own link, so a pane that a worker starts stays in the same group.
        caller_labels = me.get("labels") or {}
        link = coordinator_link(me.get("address")) if core_role(me) == "coordinator" \
            else coordinator_link(caller_labels.get(COORDINATOR_LABEL))
        if link:
            labels[COORDINATOR_LABEL] = link
    if r["model"]:
        # The model and the thinking level in force: herdr-core puts them into its notes to the parent, for example
        # `<hc>t7 proj-worker-1 (claude-opus-5-5 medium) is blocked (permission). ...</hc>`.
        labels["agent.model"] = r["model"]
        if r["thinking"]:
            labels["agent.thinking"] = r["thinking"]
    run = ["run", "--json", "--bg", "--keep", "--outlive-parent", "--name", name, "--cwd", cwd]
    for key, value in labels.items():
        run += ["--label", f"{key}={value}"]

    print(model_message(r), file=sys.stderr)
    if opts["dry_run"]:
        shown = [x if len(x) < 100 else x[:60].replace("\n", " ") + f"... ({len(x)} chars)" for x in command]
        print(json.dumps(dict(summary, dry_run=True, command=["hc", *run, "--", *shown])))
        return
    code, data, raw = hc(*run, "--", *command, timeout=60)
    address = data.get("address") if isinstance(data, dict) else None
    if code != 0 or not address:
        fail(f"hc run started no terminal: {raw[:400]}", EXIT["failed"])
    write_record(address, dict(summary, pane_id=address, owner_pane_id=me["address"],
                               workspace_id=labels["herdr.space"], created_at_epoch=time.time()))
    state = app_wait(address, int(opts["start_timeout"]))
    if state == "exited":
        remove_record(address)
        fail(f"the agent ended at once; read its screen with `hc read {address}`", EXIT["failed"])
    out = dict(summary, pane_id=address, placement=how, status=state or "started")
    if state in APP_READY:
        print(json.dumps(out))
        return
    print(json.dumps(dict(out, status="blocked" if state == "blocked" else "no status yet")))
    print("The agent gave no ready status (for example a startup question such as folder trust). "
          f"Read it with `hc read {address}`, show a question to the user, and wait for the decision.", file=sys.stderr)
    print_screen(lambda: core_screen(address, 40), f"hc read {address}")
    sys.exit(EXIT["startup_question"])


def set_agent_meta(pane, r):
    """Record the resolved model and thinking on the Herdr agent record of the pane.

    Herdr builds without `pane.set_agent_meta` answer `invalid_request`; the spawn still counts.
    Returns True when Herdr recorded the values, else False (also when there is nothing to record).
    """
    params = {"pane_id": pane}
    for key in ("model", "thinking"):
        if r.get(key):
            params[key] = r[key]
    if len(params) == 1:
        return False
    reply = api("pane.set_agent_meta", params)
    if not isinstance(reply, dict) or "result" not in reply:
        code = error_code(reply) if isinstance(reply, dict) else "no reply"
        print(f"warning: Herdr did not record model and thinking for {pane} ({code})", file=sys.stderr)
        return False
    return True


def ensure_layout_readonly():
    """For --dry-run: describe the caller and change nothing."""
    from _common import workspace_label
    me = os.environ.get("HERDR_PANE_ID")
    code, data, raw = herdr("pane", "get", me or "")
    if not data or error_code(data):
        return {}
    p = data["result"]["pane"]
    return {"workspace_id": p["workspace_id"], "workspace": workspace_label(p["workspace_id"]),
            "tab_id": p["tab_id"], "pane_id": p["pane_id"]}


if __name__ == "__main__":
    main()

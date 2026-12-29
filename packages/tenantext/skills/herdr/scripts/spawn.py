#!/usr/bin/env python3
"""Start one new agent in the tab of its role. Does not send a task.

Usage: spawn.py [--harness pi|claude|agy] --role coordinator|researcher|scout|worker|reviewer
                [--account 1|2|3] [--model NAME] [--thinking LEVEL] [--cwd PATH] [--interactive]
                [--strict] [--unattended] [--owner-word TEXT] [--handoff-file PATH] [--start-timeout SECONDS]
                [--dry-run]
                [-- <extra native arguments>]

Inputs
  --harness      the agent program: pi, claude or agy (the Antigravity CLI; see SPAWN.md, "The agy harness").
                 Optional with a name of the model table (below): the row gives it, and another harness is refused
  --role         sets the tab, the focus and the access (read or write); see roles.json
  --account      claude: start the program claude1, claude2 or claude3 in place of claude, with the login of that
                 account slot (docs/claude-accounts.md). Install them with
                 node packages/tenantext/claude-code/install-launcher.mjs --slots
                 A name of the model table (in --model, the role models or models.json): that account of its row, for
                 each harness; it also starts an account that the meter shows bad, with a warning
  --model        a name of the model table of the owner (SPAWN.md, "Model table"), for example opus5.6xhigh or
                 "astra medium": the row gives the harness, the account and the model ID, the end of the name the level.
                 An exact ID (with `/`, or a model of the table) is never looked up in the table
                 pi: provider/model, or a model name that `pi --list-models` finds one time
                 claude: a model ID or an alias of the claude CLI (opus, claude-opus-5-6)
                 agy: a slug of `agy models` (the first column)
                 absent: the role models in force (below) or models.json must name one for the role and the
                 harness, else spawn.py starts no pane and exits with 2 (agy: it starts with its own default model)
  --thinking     off|minimal|low|medium|high|xhigh|max  (claude: low is the minimum;
                 agy: low|medium|high|xhigh|max, given as --effort)
                 absent: the role models in force give their level for the same harness and account (also with
                 an explicit model; not to an agy slug that carries an effort), else models.json supplies a level
                 when no model is named, or for a table name with no level (in the request or in the role models in
                 force; also its name with a level for the same row), else the harness chooses
  --interactive  the user works in this session: no task session result format. coordinator implies it
  --strict       apply hard tool limits: read roles cannot edit files, and Claude Code web
                 roles get only the MCP servers of the catalog. Pi keeps its servers. Without it,
                 the role prompt gives an order of preference with fallbacks and removes no tool,
                 except the desktop tools of the computer-use module for read roles and the tools
                 of "Smaller session starts" (SPAWN.md)
  --unattended   claude write roles only: allow edits in advance.
                 The auto mode decides each shell command.
  --owner-word   a later word of the owner for this task or this role (rule 10 of roles/coordinator.md): a task-role
                 pane whose inputs differ from the role models in force starts, and the output records the text.
                 coordinator (handoff.py gives it): only the record
  --handoff-file coordinator only (handoff.py gives it): the handoff file of the new coordinator. Its record keeps the
                 path, and the section "Role models of the owner" of the file counts for the panes that it starts.
                 The section "Free review" with `State: on.` puts the free review on in the record
  --dry-run      print the resolved values and the command; create nothing

Role models: for a researcher, scout, worker or reviewer that a coordinator pane starts, the newest of these sources
gives the harness, account, model and thinking level (SPAWN.md, "Role set launch"): a role models line of the owner or
of herdr-role-set in the transcript of the coordinator (not in a fenced block or a block quote), the section "Role
models of the owner" of the handoff file in the record of the coordinator, and the Start notice record of its terminal.
Without --model they give the model. The check compares the final launches: harness, account, model ID and level
(a name of the model table resolves on both sides; a Pi short name that `pi --list-models` resolves to the same ID is
the same). A role part that names no table name reads as before the table; a part that names a table name and does
not read stays in force and matches no launch. A reviewer passes with the inputs of a reviewer slot that
the role models in force name (`reviewer` or `reviewer2` to `reviewer4`); the slots of models.json give defaults only.
A slot whose model is not available is no match. While the free review of the calling coordinator is on
(free_review.py), a strict Pi reviewer with exactly the model and thinking level of its config passes too. Inputs
that differ, and a native model, provider, thinking or effort argument after -- (for Claude also --settings), start
nothing (exit 5) unless --owner-word is given; a refusal of the model table (a bad account) exits with 2. Limits: an agy coordinator has no
transcript that spawn.py can read, so a line pasted from Copy Subagents does not count for it (the owner uses Start or
Copy All). On Herdr 1 a line that another pane sends by a path other than ask.py counts like a line of the owner.

Placement and names are fixed; see LAYOUT.md. The name is <project>-<role>-<n>.
On the herdr-core backend (a pane of the Herdr app) the agent starts through `hc run`; see SPAWN.md.
agy has no flag for a role prompt: spawn.py writes the role prompt file, and when the pane is ready it sends one
first message through ask.py that tells the session to read the file. The pane counts as ready after that turn.
Full edition: agy_skip has separate settings per space for coordinator starts (including handoffs) and task
roles without --interactive. Each enabled launch gets --dangerously-skip-permissions and session-only
trustedWorkspaces for the real --cwd. The launch JSON sets agy_skip to true.
Prints one JSON line. Exit codes: 0 ready | 2 bad input, or Claude Code does not trust the folder of --cwd (the owner
  opens claude there one time and answers the question; this script sets no trust); nothing was started
  4 the agent stopped at a startup question | 1 start failed (the new pane is closed again)
  5 the inputs differ from the role models in force, nothing was started
"""
import bisect
import contextlib
import io
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import _common  # noqa: E402
__doc__ = _common.edition_doc(__doc__)
import free_review  # noqa: E402
import handoff_text  # noqa: E402
import model_table  # noqa: E402
from _common import (COORDINATOR_LABEL, STATE_DIR, agent_info, api, catalog_lines, clip, coordinator_link, core_get, core_local, core_screen_shown, core_project, core_role, core_role_tab, ensure_layout, error_code, exit_codes, hc, herdr,  # noqa: E402
                     herdr_app_pane, live_agents, load_catalog, load_launch, make_name, mcp_servers, pane_label, panes, place_role_tab,
                     read_record, remove_record, require_backend, require_herdr_env, say_name, screen_tail, tabs, write_record)
from role_models_text import ACCOUNTS, EXTRA_SLOTS, NOTICE_PREFIXES, REVIEWER_SLOTS, ROLES_SECTION, message_lines, slot_number  # noqa: E402

EXIT = exit_codes("spawn")
# herdr_spawn (herdr-watch) shows the last 2000 characters of stderr: the screen text at exit 4 and its header fit in them.
SCREEN_CHARS = 1500

THINKING = _common.THINKING
HARNESSES = ("pi", "claude", "agy")
AGY_EFFORT = _common.AGY_EFFORT
# A line of `agy models` is `slug<TAB>name`: the slug of a model is the first column.
AGY_SLUG = re.compile(r"([a-z0-9][a-z0-9._-]*)\t+\S")
# The print mode, the initial-prompt mode and the ACP server of agy: the skill never starts them.
# The names are flag names without dashes: agy reads its flags with the Go `flag` package, which takes
# `-print` and `--print` as the same flag. `acp` is a subcommand.
AGY_REFUSED_FLAGS = ("p", "print", "prompt", "i", "prompt-interactive")
AGY_REFUSED_COMMANDS = ("acp",)
# agy has no system-prompt flag, so its first message points to the role prompt file and makes coordinator vs task
# identity explicit (SPAWN.md, "The agy harness"). The opening sentence keeps the prefix that skill-doctor parses.
AGY_FIRST_MESSAGE_COORDINATOR = (
    "Read the file {path}. It gives your role (coordinator) and the rules of this primary coordinator session. "
    "Follow it for this session. Reply with only coordinator. Wait for the next message before starting work.")
AGY_FIRST_MESSAGE_INTERACTIVE = (
    "Read the file {path}. It gives your role ({role}) and the rules of this interactive primary session. "
    "Follow it for this session. Reply with only {role}. Wait for the next message before starting work.")
AGY_FIRST_MESSAGE_TASK = (
    "Read the file {path}. It gives your role ({role}), the rules, and the result format of this scoped task session. "
    "Follow it for the task in this session. Reply with only {role}. Wait for the next message before starting work.")
AGY_FIRST_SECONDS = 300  # the longest wait for the turn of the first message
# The line on stderr that names a started agy pane before the wait for its first turn. The last stdout line
# stays the one JSON result; a caller that stops spawn.py during the wait reads this line (contract.json).
AGY_STARTED_PREFIX = _common.CONTRACT["spawn"]["started_line_prefix"]
# The note of ask.py for a reply with no result block. The reply of the first message is one line by design.
ASK_NO_BLOCK_NOTE = _common.CONTRACT["ask"]["no_block_note"]
CLAUDE_READ_TOOLS = ("Read Grep Glob Bash(rg:*) Bash(ls:*) Bash(cat:*) Bash(git log:*) "
                     "Bash(git diff:*) Bash(git show:*) Bash(git status:*) Bash(git grep:*)")
# Each agent can use this skill: read panes, prompt other agents, start agents.
CLAUDE_HERDR_TOOLS = (f"Skill Bash(python3 {HERE}/:*) Bash(herdr agent:*) "
                      "Bash(herdr pane neighbor:*) Bash(herdr pane get:*) Bash(herdr pane layout:*) "
                      "Bash(herdr tab list:*) Bash(herdr workspace list:*) Bash(herdr --skill) "
                      "Bash(jq:*) Bash(test:*) Bash(echo:*)")
# Keep the wildcard for Linux and older Mac profiles. The new Mac extension has no common prefix.
PI_DESKTOP_TOOLS = "computer_use_*"
PI_MACOS_DESKTOP_TOOLS = ("find_roots", "observe_ui", "search_ui", "expand_ui", "inspect_ui", "act_ui",
                          "read_text", "wait_for", "launch_browser", "navigate_browser", "evaluate_browser")
CLAUDE_DESKTOP_TOOLS = "mcp__plugin_computer-use-linux_computer-use-linux"
# Tools that each session pays for at its start and that the kit does not use (SPAWN.md, "Smaller session starts").
CLAUDE_UNUSED_TOOLS = "Workflow ReportFindings ListAgents"
CLAUDE_TASK_UNUSED_TOOLS = CLAUDE_UNUSED_TOOLS + " ScheduleWakeup"  # a coordinator keeps it: /loop needs it


def fail(msg, code=EXIT["invalid"]):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def parse(argv):
    extra = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    opts = {"harness": None, "role": None, "account": None, "model": None, "thinking": None,
            "owner_word": None, "handoff_file": None, "handoff_attempt": None, "cwd": os.getcwd(), "start_timeout": "60",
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
    for role, harnesses in roles.items():
        # Only the reviewer has slots (SPAWN.md, "Reviewer slots").
        check_object(harnesses, set(HARNESSES) | ({"slots"} if role == "reviewer" else set()), f"roles.{role}")
        for harness, entry in harnesses.items():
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
    if TABLE:
        for row in TABLE["rows"]:
            for role in row.get("limits", {}):
                if role not in roles:
                    fail(f"{TABLE['path']}: row {row['alias']}.limits.{role} is not a role in roles.json")
    if opts["harness"] is None:
        fail(f"--harness is missing. Give --harness ({', '.join(_common.EDITION_HARNESSES)}), or give a name of the "
             "model table in --model: its row gives the harness. No pane was started.")
    if opts["harness"] not in HARNESSES:
        fail(f"--harness must be one of: {', '.join(_common.EDITION_HARNESSES)}")
    if opts["harness"] not in _common.EDITION_HARNESSES:
        fail(f"--harness {opts['harness']} is not part of this kit edition; it starts: "
             f"{', '.join(_common.EDITION_HARNESSES)}. No pane was started.")
    if opts["role"] not in roles:
        fail(f"--role must be one of: {', '.join(roles)}")
    role = roles[opts["role"]]
    harness = opts["harness"]
    account = opts.get("account")
    # --account with another harness than claude: the account of the table row that the role models or models.json
    # name (no --model; a table name in --model takes its account in apply_table).
    row_account = None
    if account is not None:
        if harness != "claude":
            if opts["model"] is not None or TABLE is None:
                fail("--account applies only to --harness claude, or to a name of the model table"
                     if "claude" in _common.EDITION_HARNESSES else
                     "--account applies only to a name of the model table in this kit edition, which starts: "
                     f"{', '.join(_common.EDITION_HARNESSES)}. No pane was started.")
            row_account, account = account, None
        elif account not in ACCOUNTS:
            fail(f"--account must be one of: {', '.join(ACCOUNTS)}")
        else:
            check_account_program(account)
    # The role models in force (check_role_models) give the model and the thinking level before models.json, for the
    # same harness and account (in_force_for).
    same = in_force_for(opts, in_force)
    if same and in_force.get("table") is not None and opts["model"] is None and account is None:
        account = in_force.get("account")  # a table role gives its account (claude) to a request with no model
        check_account_program(account)
    taken = same and opts["model"] is None
    defaults = ({} if opts["model"] is not None else in_force if taken
                else local_default(cfg, opts["role"], harness, account))
    model = opts["model"] if opts["model"] is not None else defaults.get("model")
    source = ("request" if opts["model"] is not None else f"role models, {in_force['kind']}" if taken
              else "models.json" if model else "harness default")
    # A name of the model table: from the request (apply_table), from the role models in force (normalized), or from
    # models.json (resolved here). The row can give the account.
    table = opts.get("table") or (in_force.get("table") if taken else None)
    if table is not None and source != "request" and (row_account or account) not in (None, table["account"]):
        # Another account of the row of the role: the row by its alias; the level follows below, as for each name.
        table = table_lookup(table["row"], harness=harness, account=row_account or account)
        model = table["model"]
    elif table is None and source == "models.json":
        # The level of the request wins over the level of the models.json entry, as for a model ID.
        table = table_lookup(model, harness=harness, account=row_account or account, thinking=defaults.get("thinking"))
        if table is not None:
            model, account = table["model"], table["claude_account"]
            check_account_program(account)
    if row_account is not None and table is None:
        fail("--account applies only to --harness claude, or to a name of the model table")
    if table is not None and source != "request":
        source += f", model table name {table['name']}"
    elif table is not None:
        source = f"model table name {table['name']}"
    # An agy slug that carries an effort (`-high`) keeps that effort: the role models give no thinking level to it.
    own_effort = harness == "agy" and opts["model"] is not None and opts["model"].rsplit("-", 1)[-1] in AGY_EFFORT
    thinking = (opts["thinking"] if opts["thinking"] is not None
                else in_force.get("thinking") if same and not own_effort else defaults.get("thinking"))
    if thinking is None and table is not None and table["thinking"]:
        thinking = table["thinking"]  # the level at the end of the name (models.json: `quickhigh` with no `thinking`)
    level_row = table or (in_force.get("table") if same else None)
    if thinking is None and level_row is not None and not level_row["thinking"]:
        # A table name with no level (in the request or the role models in force): the level of models.json for the
        # role and the harness: its `thinking`, else the level in its name when that name names the same row.
        default = local_default(cfg, opts["role"], harness, account)
        thinking = default.get("thinking") or default_level(default.get("model"), level_row)
    if thinking is not None and thinking not in THINKING:
        fail(f"--thinking must be one of: {', '.join(THINKING)}")
    if harness == "claude" and thinking in ("off", "minimal"):
        thinking = "low"
    if table is not None:
        if thinking is not None and thinking not in table["levels"]:
            fail(f"the row {table['row']} of the model table lists no level {thinking}. Give one of: "
                 f"{', '.join(table['levels'])}. No pane was started.")
        if model_table.LEVEL_SLOT in table["pattern"]:  # agy: the slug of the row carries the level in force
            if thinking is None:
                fail(f"the model table name {table['name']} needs a level for {table['pattern']} (for example "
                     f"{table['row']}{table['levels'][0]}). No pane was started.")
            model = table["pattern"].replace(model_table.LEVEL_SLOT, thinking)
    if model and harness == "pi":
        model = resolve_pi_model(model) if lookup_timeout is None else resolve_pi_model(model, timeout=lookup_timeout)
    effort = None
    if harness == "agy":
        model, effort = (resolve_agy(model, thinking, opts) if lookup_timeout is None
                         else resolve_agy(model, thinking, opts, timeout=lookup_timeout))
    primary = opts["interactive"] or role["session"] == "primary"
    out = {"harness": harness, "role": opts["role"], "model": model, "model_source": source, "thinking": thinking,
           "strict": bool(opts.get("strict")),
           "session": "primary" if primary else "subagent", "access": role["access"],
           "web": role["web"], "focus": role["focus"]}
    # Match the final provider/model, also for an exact ID that bypassed name resolution.
    if harness == "pi" and model and TABLE:
        for row in TABLE["rows"]:
            limits = row.get("limits", {}).get(opts["role"])
            if limits and model.lower() in model_table.row_ids(row):
                out["limits"] = limits
                break
    if harness == "agy":
        out["effort"] = effort  # the value of --effort, or None when the slug carries the effort
    if account is not None:
        out["account"] = account
    if table is not None:
        out["table"] = dict(table, model=model, thinking=thinking)
    return out


def default_level(name, hit):
    """The level at the end of the models.json name `name` when it names the row of the launch `hit`, else None."""
    try:
        other = model_table.lookup(TABLE, name, harness=hit["harness"]) if name else None
    except model_table.Refusal:
        return None
    return other["thinking"] if other is not None and other["row"] == hit["row"] else None


def check_account_program(account):
    """Refuse (exit 2) a Claude account whose program claude<N> is not on PATH. A kit edition without the harness
    claude refuses each account before it imports harness_claude, which that edition leaves out."""
    if account is not None and "claude" not in _common.EDITION_HARNESSES:
        fail(f"--account {account} needs the harness claude, which is not part of this kit edition; it starts: "
             f"{', '.join(_common.EDITION_HARNESSES)}. No pane was started.")
    if account is not None and not shutil.which(f"claude{account}"):
        from harness_claude import SLOT_INSTALL
        fail(f"the program claude{account} is not on PATH. Install it with: {SLOT_INSTALL}. No pane was started.")


def check_folder_trust(r, cwd):
    """Refuse (exit 2) a claude pane in a folder that Claude Code does not trust: it would stop at the trust question.
    Only the owner answers that question; this script sets no trust. In doubt the start goes on."""
    if r["harness"] != "claude":
        return
    from harness_claude import untrusted
    if untrusted(cwd, r.get("account")):
        fail(f"Claude Code does not trust the folder {cwd}. The owner opens `{program(r)}` one time in that folder and "
             "answers the trust question (in a Git worktree the answer counts for the main checkout). Then start again. "
             "No pane was started.")


# ---------------------------------------------------------------------------
# The model table of the owner (model_table.py; SPAWN.md, "Model table"). No table file: nothing changes.
# ---------------------------------------------------------------------------
# The table of this launch: main() loads it one time, before the resolution (load_table), and the request, the role
# models and the account check use this one snapshot. None: no table file (or not loaded yet).
TABLE = None
PI_IDS = None  # Collect the unfiltered listing only for a native override with role limits.


def load_table():
    """Load the model table one time for this launch into TABLE, and return it (None when there is no table file). A
    table that is not valid exits with 2, for each launch."""
    global TABLE
    try:
        TABLE = model_table.load()
    except model_table.TableError as exc:
        fail(f"the model table is not valid: {exc}. No pane was started.")
    return TABLE


def table_lookup(name, **kw):
    """The launch of a table name (model_table.lookup), or None for an exact model ID. A refusal exits with 2."""
    try:
        return model_table.lookup(TABLE, name, **kw)
    except model_table.Refusal as exc:
        fail(f"{exc} No pane was started.")


def apply_table(opts):
    """The request with a table name in --model resolved to the harness, the account, the model ID and the level of
    its row. An exact model ID, and a request with no table file, come back unchanged."""
    hit = table_lookup(opts["model"], harness=opts["harness"], account=opts.get("account"),
                       thinking=opts["thinking"]) if opts["model"] else None
    if hit is None:
        return opts
    return dict(opts, harness=hit["harness"], account=hit["claude_account"], model=hit["model"],
                thinking=hit["thinking"], table=hit)


def check_table_account(r, explicit):
    """Refuse a launch whose table account has no login or no quota (exit 2). The rows that apply: the row of the
    launch (r["table"]: a table name in the request, the role models in force or models.json) and the row of each role
    choice with the same final launch (r["role_tables"], with_role_rows). Only an --account on this command line
    (`explicit`; never empty) skips the refusal: it prints a warning."""
    hits = [hit for hit in (r.get("table"), *r.pop("role_tables", ())) if hit is not None]
    if TABLE is None:
        return
    problems, seen = [], set()
    for hit in hits:
        key = (hit["row"], hit["harness"], hit["account"])
        problem = None if key in seen else model_table.account_problem(TABLE, hit, explicit=explicit)
        seen.add(key)
        if problem is not None:
            problems.append(problem)
    if not problems:
        return
    if explicit:
        warning = f"{' '.join(problems)} The explicit --account starts the pane anyway."
        r["warning"] = warning
        print(f"warning: {warning}", file=sys.stderr)
        return
    fail(f"{problems[0]} No pane was started.")


# ---------------------------------------------------------------------------
# The role models of the owner in force for the calling coordinator (SPAWN.md, "Role set launch"; rule 10 of
# roles/coordinator.md). A task-role pane that a coordinator starts must take these inputs unless --owner-word
# carries a later word of the owner.
# ---------------------------------------------------------------------------
TASK_ROLES = ("researcher", "scout", "worker", "reviewer")
# A line of a block quote: a role models line inside one does not count, nor inside a fence (handoff_text.next_fence).
QUOTE = re.compile(r" {0,3}>")
# The tags of a forwarded block as herdr-core types them (crates/herdr-core/src/notes.rs, `tagged` and `note`): the
# opener of a message of another agent pane, `<hc from="t11 name">` (_common.HC_WRAPPER), with ` reach="..."` on the
# first message to a worker; the opener of a note about a child pane, `<hc>` with the address of the child and a space
# (`<hc>t7 worker exited (exit 0). ...`, also `<hc>host/t7 ...`); the end `</hc>`. Each other `<hc...>` is text.
FORWARDED_TAG = re.compile(r'<hc from="[^"]*"(?: reach="[^"]*")?>|<hc>(?=(?:[^\s/<>]+/)?t[1-9][0-9a-z]* )|</hc>')
# A run of backticks: it opens or closes an inline code span (in_code_span).
BACKTICKS = re.compile(r"`+")
# The native arguments after -- that set the model, the provider or the thinking level of a harness (pi: --model,
# --models, --provider, --thinking; claude: --model, --fallback-model, --effort; agy: --model, --effort), in each
# spelling: one or two dashes, and `=value`. Claude also takes --settings (a file or JSON): its `env` can set
# CLAUDE_CODE_EFFORT_LEVEL, which wins over --effort, and its model routing.
NATIVE_MODEL_FLAGS = ("model", "models", "provider", "thinking", "effort", "fallback-model")
NATIVE_MODEL_FLAGS_OF = {"claude": NATIVE_MODEL_FLAGS + ("settings",)}
# A role models part names a role or a reviewer slot (reviewer2 to reviewer4; role_models_text.REVIEWER_SLOTS) and
# starts with --harness. With a model table, a part that starts with --model counts too when it names a table name
# (TABLE_NOTICE_PART, TABLE_SECTION_LINE); with no table file the readers are those of before the table.
# The role `coordinator` is the target of the next handoff: only handoff.py checks it (role_models_in_force).
ROLE_KEY = "coordinator|researcher|scout|worker|reviewer[2-4]?"
NOTICE_PART, TABLE_NOTICE_PART = (
    re.compile(rf"(coordinator \(next handoff\)|researcher \(also scout\)|{ROLE_KEY}): ({flag} .*?)"
               rf"(?=; (?:{ROLE_KEY})\b|\.(?: |$))") for flag in ("--harness", "--model"))
SECTION_LINE, TABLE_SECTION_LINE = (
    re.compile(rf"- ({ROLE_KEY}): `({flag} [^`]*)`$") for flag in ("--harness", "--model"))
# The notice record of role_set.py (RESULT_FOLDER/NOTICE_RECORD): the Start notice of each coordinator address.
NOTICE_RECORD = os.path.join("role-set", "notice-last.json")
# Claude Code: the prompt sources of a message that a person typed or queued (no tool result, hook or SDK prompt).
OWNER_PROMPT_SOURCES = (None, "typed", "queued")
INPUT_FLAGS = {"--harness": "harness", "--account": "account", "--model": "model", "--thinking": "thinking"}


def plain_inputs(text):
    """The spawn.py inputs of one role from `--harness H [--account N] --model M [--thinking T]`, or None: the reader
    of before the model table, where each value is one word."""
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


QUOTES = "\"'`"


def unquoted(text):
    """`text` without one pair of matching quotes around it (`"quick high"`), else `text`."""
    return text[1:-1] if len(text) > 1 and text[0] == text[-1] and text[0] in QUOTES else text


def names_table(text):
    """True when the --model value of the role part `text` names a table name: the whole value (the words up to the
    next flag) or its first word, each without quotes. Only such a part reads with the model table (parse_inputs)."""
    words = text.split()
    if "--model" not in words:
        return False
    i = words.index("--model") + 1
    value = []
    while i < len(words) and not words[i].startswith("--"):
        value.append(words[i])
        i += 1
    names = [unquoted(" ".join(value)), value[0].strip(QUOTES)] if value else []
    return any(model_table.is_name(TABLE, name) for name in names)


def parse_inputs(text, model_first=False):
    """The spawn.py inputs of one role, or None.

    A part that names no table name (names_table) reads as before the model table, with a table file and with none:
    `--harness` first, by plain_inputs; a part that starts with --model (`model_first`) is no part. A part that names
    a table name reads with the table: `--harness` can stay out, and the name can hold a space or matching quotes
    (`--model quick high`, `--model "quick high"`). Such a part that does not read gives a choice with `unusable`
    (the cause): it stays in force, and no launch matches it."""
    if TABLE is None or not names_table(text):
        return None if model_first else plain_inputs(text)
    words = text.split()
    out, i, broken = {}, 0, False
    while i < len(words):
        key = INPUT_FLAGS.get(words[i])
        if key is None or key in out or i + 1 >= len(words) or words[i + 1] in INPUT_FLAGS:
            broken = True
            break
        j = i + 2
        while key == "model" and j < len(words) and not words[j].startswith("--"):
            j += 1
        out[key] = " ".join(words[i + 1:j])
        i = j
    if model_table.is_name(TABLE, unquoted(out.get("model", ""))):
        out["model"] = unquoted(out["model"])  # a quoted table name reads as the name; a quote never stays in it
    if (not broken and model_table.is_name(TABLE, out.get("model")) and out.get("harness", "pi") in HARNESSES
            and out.get("thinking", "medium") in THINKING):
        return out
    return dict(out, unusable=f"the inputs `{text}` do not read")


def notice_roles(line):
    """The role inputs of a role models line, or None.

    A part that names no table name reads as before the table: one --harness part that does not read gives None, and a
    part that starts with --model is no part. A part that names a table name and does not read stays in force as
    `unusable`, and the other roles keep their choices (parse_inputs). A later part of the same role wins. A coordinator
    part that does not read is left out: it never changes the task roles of the line."""
    found = []
    for m in NOTICE_PART.finditer(line):
        inputs = parse_inputs(m.group(2))
        if inputs is None and m.group(1).startswith("coordinator"):
            continue
        if inputs is None:
            return None
        found.append((m.start(), m.group(1), inputs))
    if TABLE is not None:
        for m in TABLE_NOTICE_PART.finditer(line):
            inputs = parse_inputs(m.group(2), model_first=True)
            if inputs is not None:
                found.append((m.start(), m.group(1), inputs))
    roles = {}
    for _, role, inputs in sorted(found, key=lambda f: f[0]):
        roles[role.split(" ")[0]] = inputs
    return roles or None


def section_roles(text):
    """The role inputs of the section ROLES_SECTION of a handoff file, or None. A line that does not read is left
    out, and a line that starts with --model counts only when it names a table name; a line that names a table name and
    does not read stays in force as `unusable` (parse_inputs). The section and its lines count only where handoff.py
    writes them (handoff_text.section_lines): at column 0 and outside a fence. So a role line in the fenced copy of the
    screen of a blocked question, in a code block or in an indented example is no choice of the owner."""
    roles = {}
    for line in handoff_text.section_lines(text, ROLES_SECTION) or ():
        m = SECTION_LINE.match(line.rstrip())
        inputs = parse_inputs(m.group(2)) if m else None
        if m is None and TABLE is not None:
            m = TABLE_SECTION_LINE.match(line.rstrip())
            inputs = parse_inputs(m.group(2), model_first=True) if m else None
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


def without_forwarded(text):
    """`text` without each forwarded block, with its text. herdr-core wraps a message of another agent pane in
    `<hc from="t11">` and `</hc>`, and can type it into the entry of the owner, after a draft.

    A forwarded block is an opener that herdr-core types (FORWARDED_TAG: `<hc from="...">`, or `<hc>` and the address
    of a child pane) up to its `</hc>` in the same text (block_ends). Each other `<hc...>` is text and takes no `</hc>`.
    A block can hold blocks: each opener inside it needs its own `</hc>` first. An opener starts a block only in the
    text of the owner outside a fence, a block quote and an inline code span (opens_block). Each other tag is text: an
    opener with no `</hc>`, an opener in an example of the owner, an end with no block. The text after such a tag
    stays and is read as usual. A removed block becomes one space, so the text after it starts no line."""
    ends = block_ends(text)
    line_ends = list(itertools.accumulate(map(len, message_lines(text, keepends=True))))
    kept, pos, fed, owner = [], 0, 0, (None, "")
    for tag in FORWARDED_TAG.finditer(text):
        end = ends.get(tag.start())
        if end is None or tag.start() < pos:
            continue
        owner, fed = owner_state(owner, text[fed:tag.start()]), tag.start()
        line = bisect.bisect_right(line_ends, tag.end())
        rest = message_lines(text[tag.end():line_ends[line]])[0] if line < len(line_ends) else ""
        if opens_block(owner, rest):
            kept += [text[pos:tag.start()], " "]
            owner, pos, fed = owner_state(owner, " "), end, end
    kept.append(text[pos:])
    return "".join(kept)


def block_ends(text):
    """{start of an opener: end of its `</hc>`} for each opener of `text` that has one: each `</hc>` ends the last
    opener before it that has no end yet, and an `</hc>` with no such opener ends nothing."""
    ends, starts = {}, []
    for tag in FORWARDED_TAG.finditer(text):
        if tag.group() != "</hc>":
            starts.append(tag.start())
        elif starts:
            ends[starts.pop()] = tag.end()
    return ends


def owner_state(state, more):
    """The state of the text of the owner after `more`: (the fence open before its last line, as
    handoff_text.next_fence gives it; the start of that line), from `state`, the state before `more`."""
    fence, head = state
    lines = message_lines(head + more + "x")
    for line in lines[:-1]:
        fence = handoff_text.next_fence(fence, line)[0]
    return fence, lines[-1][:-1]


def opens_block(owner, rest):
    """True when an opener of a forwarded block can start one: the text of the owner before it (`owner`, its
    owner_state) leaves it outside a fence (handoff_text.next_fence, also on the fence line), a block quote and an
    inline code span (in_code_span). herdr-core types a forwarded message as plain text at the cursor, so an opener in
    one of them is an example of the owner. `rest` is the text after the opener on its line."""
    fence, head = owner
    if fence or handoff_text.next_fence(None, head)[0] or QUOTE.match(head):
        return False
    return not in_code_span(head, rest)


def in_code_span(head, rest):
    """True when a tag between `head` and `rest`, the parts of its line, is inside an inline code span: a run of
    backticks before it, with no run of the same length between them, and a run of that length after it on the line
    (CommonMark: a run with no closing run is text)."""
    runs = [(m.end() <= len(head), len(m.group())) for m in BACKTICKS.finditer(head + "<" + rest)]
    i = 0
    while i < len(runs):
        j = next((j for j in range(i + 1, len(runs)) if runs[j][1] == runs[i][1]), None)
        if j is None:
            i += 1
        elif runs[i][0] and not runs[j][0]:
            return True
        else:
            i = j + 1
    return False


def before_agent_message(text):
    """`text` up to the first message of an agent, which herdr-core types or pastes into the entry of the owner, for
    example after a draft. The message starts at the first opener (FORWARDED_TAG) with an `</hc>` somewhere after it.

    A fence, a block quote or a code span around the opener changes nothing: nothing marks where the draft ends, so
    the message itself can make them. It can also quote each tag, so nothing says where it ends: all text from its
    opener on goes, also text that the owner typed after it."""
    last = text.rfind("</hc>")
    openers = (tag.start() for tag in FORWARDED_TAG.finditer(text) if tag.start() < last and tag.group() != "</hc>")
    return text[:next(openers, None)]


def direct_lines(text):
    """The lines of a message before the first message of an agent in it (before_agent_message), outside a fenced code
    block (handoff_text.unfenced, the fence rule of the handoff file) and a block quote. A block quote is its lines that
    start with `>`: the next other line starts a separate block.

    A message splits with message_lines (str.splitlines), at each line end of Python (also U+2028, U+0085 and form
    feed), not with the Markdown rule of the handoff file: a pasted line after such a character is its own line, so a
    quote mark or a role models prefix at its start counts. ask.py quotes a notice at the same line ends."""
    for line in handoff_text.unfenced(message_lines(before_agent_message(text))):
        if not QUOTE.match(line):
            yield line


def transcript_sources(path):
    """The role models sources of a Claude Code or Pi transcript, oldest first, or None when it cannot be read.

    Each line that direct_lines gives of a message of the owner or of herdr-role-set (owner_text) and that starts with
    a role models prefix gives one source. An entry with no time takes the time of the source before it.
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
    calling process. None for agy and when no file is found."""
    if harness == "agy":
        return None
    path = _common.session_file(info)
    if not path and harness in _common.PI_AGENTS:
        path = _common.saved_pi_session(info) or pi_env_transcript()
    if not path and harness == "claude":
        path = claude_ancestor_transcript()
    return path


def notice_record_source(address, terminal):
    """The Start notice of role_set.py for the caller terminal, from its notice record, or None.

    The entry counts when its terminal pid is the pid of the caller terminal, its coordinator pid is an ancestor
    of this process and it is not older than the terminal. The key `kept` of the source is the source of the last
    coordinator choice, with its own time, also when only an earlier send of the entry names one (record_entries).
    """
    path = os.path.join(STATE_DIR, NOTICE_RECORD)
    try:
        with open(path, encoding="utf-8") as f:
            entry = (json.load(f) or {}).get(address)
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(entry, dict) or not isinstance(entry.get("value"), str):
        return None
    started = (terminal or {}).get("created_ms")
    if entry.get("tpid") != (terminal or {}).get("pid") or not _common.descends_from(entry.get("pid")):
        return None

    def source(value, when):
        if not isinstance(when, (int, float)) or (isinstance(started, (int, float)) and when < started / 1000 - 2):
            return None
        roles = value_roles(value)
        return {"kind": "Start notice record", "where": f"{path} ({address})", "time": when, "roles": roles} if roles else None
    found = source(record_value(entry), entry.get("time"))
    kept = next((e for e in record_entries(entry) if isinstance(e.get("coordinator"), str)), None)
    if found and kept:
        found["kept"] = source(kept["coordinator"], kept.get("time"))
    return found


def record_entries(entry):
    """The sends of a notice record entry, the newest first: the entry itself, then its `older` ones, each without that
    key (role_set.write_notice_record). [] for no entry."""
    if not isinstance(entry, dict):
        return []
    older = entry.get("older")
    return [{k: v for k, v in e.items() if k != "older"}
            for e in (entry, *(older if isinstance(older, list) else ())) if isinstance(e, dict)]


def record_value(entry):
    """The value of a notice record entry: its coordinator part, then its task roles. role_set.py keeps the coordinator
    part in a key of its own (write_notice_record), because an older value_roles refuses a value that names it."""
    return ",".join(v for v in (entry.get("coordinator"), entry.get("value")) if v and isinstance(v, str))


def value_roles(value):
    """The role inputs of a notice record value `<role>:<harness>:<model>[:<thinking>],...`, or None.

    The role can be a reviewer slot (reviewer2 to reviewer4), and the harness claude1, claude2 or claude3 (claude with that
    account), as in the `roles=` value of handoff.py. A coordinator part that does not read is left out, as in notice_roles."""
    roles = {}
    for part in value.split(","):
        fields = part.split(":")
        own = fields[0] == "coordinator"
        if len(fields) not in (3, 4) or fields[0] not in ("coordinator", *TASK_ROLES, *EXTRA_SLOTS):
            if own:
                continue
            return None
        account = fields[1][len("claude"):] if fields[1] in [f"claude{n}" for n in ACCOUNTS] else None
        inputs = parse_inputs(f"--harness {'claude' if account else fields[1]}" + (f" --account {account}" if account else "")
                              + f" --model {fields[2]}" + (f" --thinking {fields[3]}" if len(fields) == 4 else ""))
        if inputs is None and own:
            continue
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


def role_models_in_force(app, coordinator=False):
    """The newest role models source of the calling coordinator session, or None (no check): the newest that names a
    task role, or with `coordinator` the newest that names the coordinator (the target of the next handoff). So a
    source with only one of the two kinds never hides an older choice of the other kind.

    The sources: the role models lines of the owner and of herdr-role-set in the transcript of the caller (none for
    agy), the section of the handoff file in the record of the caller (handoff.py gives it to spawn.py as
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
        notice = notice_record_source(address, terminal)
        sources += [notice, (notice or {}).get("kept")]
    return newest_source([s for s in sources if s and ("coordinator" in s["roles"] if coordinator
                                                       else s["roles"].keys() - {"coordinator"})])


def role_inputs(source, role):
    """The inputs of `role` in a role models source; the researcher choice also applies to the scout."""
    roles = source["roles"]
    inputs = roles.get(role) or (roles.get("researcher") if role == "scout" else None)
    return dict(inputs, kind=source["kind"]) if inputs else None


def shown_inputs(i):
    if i.get("unusable"):
        return f"--model {i.get('model')} (not usable: {i['unusable']})"
    return (f"--harness {i['harness']}" + (f" --account {i['account']}" if i.get("account") else "")
            + (f" --model {i['model']}" if i.get("model") else "") + (f" --thinking {i['thinking']}" if i.get("thinking") else ""))


def effective(r):
    """The final launch (harness, account, model ID, level) of a resolved launch or of normalized role inputs: the key
    that the role models check and role_set.py compare. agy: the effort of the slug, else the level (the value of
    --effort); claude: off and minimal are low."""
    thinking = r.get("thinking")
    if r["harness"] == "agy":
        suffix = (r.get("model") or "").rsplit("-", 1)[-1]
        thinking = suffix if suffix in AGY_EFFORT else thinking
    elif r["harness"] == "claude" and thinking in ("off", "minimal"):
        thinking = "low"
    return r["harness"], r.get("account"), r.get("model"), thinking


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
    if opts["role"] == "coordinator":  # handoff.py adds the choice, its source and the way out (owner_target)
        print(f"error: another target than the coordinator choice of the owner: {given}.", file=sys.stderr)
        sys.exit(EXIT["role_models"])
    print(f"error: the role models in force give the {named} (source: {source['kind']}, {source['where']}); {given}. "
          "Start the pane with these inputs (the same launch after the model table), or leave --model and --thinking out, "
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


def in_force_for(opts, inputs):
    """True when the role choice `inputs` gives the missing values of the request `opts` in resolve (the role models
    in force): the same harness, and the account of the request as written. A choice with no table name, or a request
    with a model: the same account, as before the table. A choice with a table name and a request with no model: no
    account (resolve then takes the account of the role) or an account that its row has (that account of the row)."""
    if inputs is None or inputs.get("unusable") or inputs["harness"] != opts["harness"]:
        return False
    account, hit = opts.get("account"), inputs.get("table")
    if hit is None or opts["model"] is not None:
        return inputs.get("account") == account
    return account is None or account in hit["accounts"]


def same_launch(opts, cfg, inputs, known=None):
    """The resolved launch of the request when its final launch (effective: harness, account, model ID, level in
    force) equals the final launch of the role choice `inputs`, else None. Both sides resolve with resolve(); missing
    values of the request come from `inputs` (in_force_for). Each shortcut below gives the answer of the full
    comparison in every case. `known`: the resolved role choices of this launch (slot_launch)."""
    if inputs.get("unusable"):
        return None  # a role choice that does not resolve is in force, and no launch matches it
    if opts["model"] is None and not in_force_for(opts, inputs):
        # The request takes its model from no other source than this choice to match it: another harness, or an
        # account that the choice cannot give, is no match (a choice with no table name: as before the table).
        return None
    if inputs["harness"] != opts["harness"]:
        return None  # the resolution never changes the harness
    if inputs.get("table") is None and inputs.get("account") != opts.get("account"):
        return None  # a choice with no table name: its account is its final account, as before the table
    if inputs.get("table") is not None and opts["model"] is None and opts["thinking"] is not None and (
            "low" if opts["harness"] == "claude" and opts["thinking"] in ("off", "minimal") else opts["thinking"]
    ) not in inputs["table"]["levels"]:
        return None  # a level that the row of the choice does not list never gives its launch
    # agy takes only an exact slug of `agy models`: another final slug is no match, and needs no lookup. Only a slug of
    # a table row with <level> is not final yet.
    if (opts["harness"] == "agy" and opts["model"] is not None and opts["model"] != inputs["model"]
            and not any(side.get("table") is not None and model_table.LEVEL_SLOT in side["model"]
                        for side in (opts, inputs))):
        return None
    r = resolve(opts, cfg, in_force=inputs)
    # The same text, with no table name on either side and the same account, gives the same launch: no second lookup
    # (`pi --list-models`, `agy models`). Else the final launch of the role choice is resolved and compared.
    if (opts.get("table") is not None or inputs.get("table") is not None
            or (opts["model"] or inputs["model"], opts["thinking"] or inputs.get("thinking"))
            != (inputs["model"], inputs.get("thinking"))):
        theirs = slot_launch(opts, cfg, inputs, known)
        if theirs is None or effective(r) != effective(theirs):
            return None
    return r


def slot_launch(opts, cfg, inputs, known=None):
    """The resolved launch of the role models `inputs`, or None when the lookup refuses them (exit 2, for example a
    model that the list no longer has): such a slot is no match, and the check goes on to the next slot.

    `known` (a dict, by choice) keeps each result for this launch: a choice resolves one time, so a later lookup that
    fails never removes a match that same_launch has proved (with_role_rows)."""
    if known is not None and id(inputs) in known:
        return known[id(inputs)]
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            theirs = resolve(dict(opts, model=inputs["model"], thinking=inputs.get("thinking"),
                                  table=inputs.get("table"), account=inputs.get("account")), cfg)
    except SystemExit as exc:
        if exc.code != EXIT["invalid"]:
            sys.stderr.write(err.getvalue())
            raise
        theirs = None
    if known is not None:
        known[id(inputs)] = theirs
    return theirs


def with_role_rows(r, opts, cfg, choices, known=None):
    """`r` with the table row of each role choice whose final launch equals the launch `r`, in r["role_tables"]: the
    account check of each such row applies to `r` (check_table_account), on each path and in each slot order. A launch
    with no row of its own shows the first such row in r["table"]. A launch that differs from each role choice gets the
    check of its own row only. `known`: the role choices that this launch has resolved (slot_launch)."""
    rows = []
    for _, inputs in choices:
        if inputs.get("unusable") or inputs.get("table") is None or inputs["harness"] != r["harness"]:
            continue
        theirs = slot_launch(opts, cfg, inputs, known)
        if theirs is not None and effective(theirs) == effective(r):
            rows.append(dict(inputs["table"], model=r["model"], thinking=r["thinking"]))
    if rows:
        r["role_tables"] = rows
        r.setdefault("table", rows[0])
    return r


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


def check_role_models(opts, cfg, app, extra=(), source=None):
    """Resolve the launch with the role models in force and refuse inputs that differ (exit role_models).

    A native argument after -- that sets the model, the provider or the thinking level is refused too (for Claude
    also --settings). A reviewer passes when its inputs match a reviewer slot 1 to 4 that the source in force names
    (role_choices); without --model the first slot with the same harness and account gives the model. A source that
    names no choice for the role gives no check. handoff.py gives the `source` of the coordinator choice; with none, a
    coordinator launch gets no check, and its owner word is recorded.

    Returns (resolved launch, the role_models field of the output or None)."""
    owner_word = opts.get("owner_word")
    if owner_word is not None and not owner_word.strip():
        fail("--owner-word needs the text of the later word of the owner")
    if source is None and opts["role"] in TASK_ROLES and opts["harness"] in HARNESSES:
        source = role_models_in_force(app)
    choices = role_choices(source, opts["role"]) if source else []
    # A table name in the role models is compared after resolution: the same harness, account, model ID and level.
    # A choice that does not resolve stays in force as `unusable`: no launch matches it.
    choices = [(n, model_table.normalize_inputs(TABLE, inputs)) for n, inputs in choices]
    if not choices:
        word = opts["role"] == "coordinator" and owner_word
        return resolve(opts, cfg), {"check": "owner word", "owner_word": word.strip()} if word else None
    usable = [inputs for _, inputs in choices if not inputs.get("unusable")]
    first = usable[0] if usable else None
    field = {"source": source["kind"], "where": source["where"], "inputs": shown_inputs(choices[0][1])}
    native = native_model_args(extra, opts["harness"])
    known = {}  # the resolved role choices of this launch (slot_launch): one lookup each
    if owner_word:
        field = dict(field, native_args=native) if native else field
        if (first is not None and first.get("table") is not None and first["harness"] == opts["harness"]
                and opts["model"] is None and opts.get("account") not in (None, *first["table"]["accounts"])):
            # Owner decision 5: an account that the row of the role lacks is refused (exit 2); models.json gives
            # no other model or level for the role. A request with --model replaces the role.
            table_lookup(first["table"]["row"], harness=opts["harness"], account=opts["account"])
        # A new target of a handoff with its own model takes no level of the older choice: the owner did not give it.
        own_target = opts["role"] == "coordinator" and opts["model"] is not None
        r = with_role_rows(resolve(opts, cfg, in_force=None if own_target else first), opts, cfg, choices, known)
        return r, dict(field, check="owner word", owner_word=owner_word.strip())
    if native:
        refuse_role_models(source, choices, opts, native)
    for n, inputs in choices:
        r = same_launch(opts, cfg, inputs, known)
        if r is not None:
            r = with_role_rows(r, opts, cfg, choices, known)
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


# The variables that make the start of a session smaller, for each harness: (coordinator, task role).
PI_MEMORY_TOOLS = "find,search,read,rule_search"
START_VARIABLES = {
    "claude": {"ENABLE_CLAUDEAI_MCP_SERVERS": ("false", "false"), "SLASH_COMMAND_TOOL_CHAR_BUDGET": ("12000", "12000")},
    "pi": {"OPENVIKING_PI_TOOLS": (PI_MEMORY_TOOLS + ",remember,forget", PI_MEMORY_TOOLS)},
}


# Every variable that session_env can set. move.py keeps these of a session that it starts again.
SESSION_VARIABLES = (*(key for values in START_VARIABLES.values() for key in values), RECALL_COMPRESS_VARIABLE,
                     "TENANTEXT_LIMITS_MODEL", "TENANTEXT_CONTEXT_WINDOW", "TENANTEXT_PANE_COMPACT_AT_TOKENS")


def start_env(r):
    """The start variables of the harness. A value in the environment of the caller wins, also an empty one.

    A pane that the kit started carries the kit value of its own role. That value is no choice of the caller: else
    each worker of a Pi coordinator would get the tools of the coordinator.
    """
    env = {}
    for key, values in START_VARIABLES.get(r["harness"], {}).items():
        given = os.environ.get(key)
        env[key] = values[r["role"] != "coordinator"] if given is None or given in values else given
    return env


def session_env(r):
    """The start variables, the task recall switch and any Pi token limits of the resolved launch."""
    env = start_env(r)
    if r["session"] != "primary":
        env[RECALL_COMPRESS_VARIABLE] = "off"
    limits = r.get("limits", {})
    if limits:
        env["TENANTEXT_LIMITS_MODEL"] = r["model"]
    if "contextWindow" in limits:
        env["TENANTEXT_CONTEXT_WINDOW"] = str(limits["contextWindow"])
    if "compactAtTokens" in limits:
        env["TENANTEXT_PANE_COMPACT_AT_TOKENS"] = str(limits["compactAtTokens"])
    return env


def session_env_command(r):
    """The shell line that exports the session variables, or None when there are none."""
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
    # A native override needs both IDs from the same listing, not just matches for the launch model.
    command = [executable, "--list-models"] + ([key] if PI_IDS is None else [])
    try:
        p = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        fail(f"could not run `{executable} --list-models`", EXIT["failed"])
    if p.returncode != 0:
        # A failed list gives no model, also when it printed a part of the list (as for `agy models`).
        fail(f"`{' '.join(command)}` failed (exit {p.returncode}), so no model comes from its output. "
             "Check pi by hand. No pane was started.")
    out = p.stdout
    rows = [line.split() for line in out.splitlines()[1:] if len(line.split()) >= 2]
    full = [f"{p}/{m}" for p, m, *_ in rows]
    if PI_IDS is not None:
        PI_IDS.update((p.lower(), m.lower()) for p, m, *_ in rows)
    low = asked.lower()
    hits = [f for f in full if f.lower() == low]
    if not hits:
        hits = [f"{p}/{m}" for p, m, *_ in rows if m.lower() == low or m.lower().split("/")[-1] == low]
    if len(hits) == 1:
        fields = rows[full.index(hits[0])]
        if TABLE and len(fields) >= 3:
            check_listed_window(hits[0], fields[2])
        return hits[0]
    if not hits:
        near = ", ".join(full[:8]) or "none"
        fail(f"pi lists no model '{asked}'. Near matches: {near}. Give provider/model, or log in with `/login` in Pi.")
    fail(f"the model '{asked}' is ambiguous. Give one of: {', '.join(hits)}")


def check_listed_window(model, context):
    """Pi 1.10 prints exact integer K/M values and rounds fractional ones to one decimal place."""
    match = re.fullmatch(r"(\d+)(?:\.(\d))?([KM]?)", context)
    if not match:
        return
    whole, tenth, unit = match.groups()
    scale = {"": 1, "K": 1000, "M": 1000000}[unit]
    # Only refuse a rounded reading when even its upper bound is too low.
    maximum = int(whole) * scale
    if tenth is not None:
        maximum += (int(tenth) * 10 + 5) * scale // 100
    for row in TABLE["rows"]:
        if model.lower() not in model_table.row_ids(row):
            continue
        for role, limits in row.get("limits", {}).items():
            if "contextWindow" not in limits and limits.get("compactAtTokens", 0) > maximum:
                fail(f"{TABLE['path']}: row {row['alias']}.limits.{role}.compactAtTokens exceeds "
                     f"the listed context window of {model} ({context})")


AGY_GO_TRUE = ("1", "t", "T", "true", "TRUE", "True")
AGY_SKIP_ROLES = TASK_ROLES + EXTRA_SLOTS


def agy_skip_on(backend, space, *, coordinators=False):
    """True when the full-edition agy skip-permissions switch is present and turned on for (backend, space)."""
    if not backend or not space:
        return False
    try:
        import agy_skip
    except ModuleNotFoundError as exc:
        if exc.name != "agy_skip":
            raise
        return False
    return agy_skip.is_on(backend, space, coordinators=coordinators)


def agy_skip_applies(harness, role, backend, space, *, session="subagent", interactive=False):
    """Coordinator starts are primary sessions. Other interactive panes use neither setting."""
    if harness != "agy":
        return False
    if role == "coordinator":
        return agy_skip_on(backend, space, coordinators=True)
    return (role in AGY_SKIP_ROLES and session == "subagent"
            and not interactive and agy_skip_on(backend, space))


def resolve_agy_skip(r, backend, space, cwd, extra=(), *, interactive=False):
    """Apply agy_skip to `extra` when eligible; return (extra_args, applied) and set r['agy_skip'] = True.

    Shared by spawn.py and role_set.py so eligibility, real-cwd checks, duplicate avoidance, inline --settings
    merging and conflict refusals live in one place.
    """
    if not agy_skip_applies(r["harness"], r["role"], backend, space,
                            session=r.get("session"), interactive=interactive):
        return list(extra), False
    if not isinstance(cwd, str) or not cwd or "\x00" in cwd or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        fail(f"agy_skip needs an existing absolute working directory, got {cwd!r}. No pane was started.")
    real_cwd = os.path.realpath(cwd)
    new_extra = apply_agy_skip(list(extra), real_cwd)
    r["agy_skip"] = True
    return new_extra, True


def _agy_flag(arg):
    """(name, has_eq, value) for a single- or double-dash Go flag, else (None, False, None)."""
    if arg.startswith("--") and len(arg) > 2 and not arg.startswith("---"):
        body = arg[2:]
    elif arg.startswith("-") and len(arg) > 1 and not arg.startswith("--"):
        body = arg[1:]
    else:
        return None, False, None
    name, eq, value = body.partition("=")
    return name, bool(eq), value


def merge_agy_settings(raw, cwd):
    """Merge `cwd` into `trustedWorkspaces` of an inline JSON object for agy `--settings`."""
    try:
        data = json.loads(raw)
    except ValueError:
        fail(f"agy_skip conflicts with caller --settings ({raw!r}): only an inline JSON object can be merged with "
             "trustedWorkspaces (a file path or invalid JSON is refused). Pass an inline JSON object or turn "
             "agy_skip off for this space. No pane was started.")
    if not isinstance(data, dict):
        fail("agy_skip conflicts with caller --settings: the value must be an inline JSON object, not a "
             f"{type(data).__name__}. No pane was started.")
    if "trustedWorkspaces" not in data:
        data["trustedWorkspaces"] = [cwd]
    else:
        trusted = data["trustedWorkspaces"]
        if not isinstance(trusted, list) or not all(isinstance(item, str) for item in trusted):
            fail("agy_skip conflicts with caller --settings: trustedWorkspaces must be a JSON array of paths. "
                 "No pane was started.")
        if cwd not in trusted:
            data["trustedWorkspaces"] = [*trusted, cwd]
    return json.dumps(data, separators=(",", ":"))


def apply_agy_skip(extra, cwd):
    """Add `--dangerously-skip-permissions` and session-only `trustedWorkspaces` for `cwd` to agy extra arguments."""
    has_skip = False
    settings_count = 0
    out = []
    i = 0
    while i < len(extra):
        arg = extra[i]
        if arg == "--":
            out.extend(extra[i:])
            break
        name, has_eq, value = _agy_flag(arg)
        if name == "dangerously-skip-permissions":
            if has_eq and value not in AGY_GO_TRUE:
                fail(f"agy_skip conflicts with caller argument {arg!r}: turn agy_skip off for this space or "
                     "remove the argument. No pane was started.")
            has_skip = True
            out.append(arg)
            i += 1
            continue
        if name == "settings":
            settings_count += 1
            if settings_count > 1:
                fail("agy_skip conflicts with multiple caller --settings arguments: pass one inline JSON object "
                     "or turn agy_skip off for this space. No pane was started.")
            if has_eq:
                raw = value
                i += 1
            else:
                if i + 1 >= len(extra):
                    fail("agy_skip conflicts with caller --settings: missing value. No pane was started.")
                raw = extra[i + 1]
                i += 2
            out.extend(["--settings", merge_agy_settings(raw, cwd)])
            continue
        out.append(arg)
        i += 1
    prefix = []
    if not has_skip:
        prefix.append("--dangerously-skip-permissions")
    if settings_count == 0:
        prefix.extend(["--settings", json.dumps({"trustedWorkspaces": [cwd]}, separators=(",", ":"))])
    return prefix + out


def agy_refused(arg):
    """True for a native argument that starts a mode of agy that the skill never starts, in each spelling.

    Each argument counts, in each position: also after a second `--` or after a non-flag argument."""
    if arg in AGY_REFUSED_COMMANDS:
        return True
    return arg.startswith("-") and arg.lstrip("-").split("=", 1)[0] in AGY_REFUSED_FLAGS


def agy_executable():
    """The path of `agy` in PATH. Exit 2 when it is not there."""
    path = shutil.which("agy")
    if not path:
        fail("the harness agy needs the program `agy` (the Antigravity CLI) in PATH, and it is not there. "
             "Install it and sign in by hand. No pane was started.")
    return path


def resolve_agy(model, thinking, opts, timeout=60):
    """Return (model, effort) for the harness agy. Exit 2 for a value that agy does not take.

    The slug of a model can carry the effort, for example `-xhigh`. A thinking level that names another
    effort is refused; the same effort adds no --effort. A thinking level with no model or with a slug
    without an effort part becomes `--effort`. `agy models` is the authority for a slug.
    """
    executable = agy_executable()
    if opts.get("strict"):
        fail("--strict has no effect for agy: the skill sets no tool limit for it. Leave --strict out.")
    if thinking is not None and thinking not in AGY_EFFORT:
        fail(f"--thinking for agy must be one of: {', '.join(AGY_EFFORT)} (the values of agy --effort)")
    if model is None:
        return None, thinking
    try:
        p = subprocess.run([executable, "models"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        fail("could not run `agy models`. Leave --model out, or check agy by hand. No pane was started.")
    slugs = [m.group(1) for m in map(AGY_SLUG.match, (p.stdout or "").splitlines()) if m]
    if p.returncode != 0 or not slugs:
        lines = [l.strip() for l in ((p.stdout or "") + "\n" + (p.stderr or "")).splitlines() if l.strip()]
        why = next((l for l in lines if "rror" in l), lines[-1] if lines else "")
        fail(f"`agy models` listed no model (exit {p.returncode}: {why[:200]}). Sign in to agy by hand, "
             "or leave --model out for the default model of agy. No pane was started.")
    if model not in slugs:
        fail(f"agy lists no model '{model}'. Give a slug of `agy models`: {', '.join(slugs)}")
    suffix = model.rsplit("-", 1)[-1]
    if suffix in AGY_EFFORT:
        if thinking is not None and thinking != suffix:
            fail(f"the model {model} carries the effort {suffix}, and the thinking level is {thinking}. "
                 "Give the slug with the effort that you want, or leave the thinking level out.")
        return model, None
    return model, thinking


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
    with open(os.path.join(SKILL, "roles", r["role"] + ".md"), encoding="utf-8") as f:
        text = f.read().strip()
    text = render_methods(text, load_catalog(), r["role"])
    if r.get("strict"):
        text += ("\n\n## Strict launch\n\nThis session has hard tool limits. "
                 "Tools that the limits remove are not available. Report a blocker if the task needs one.")
    if r["session"] == "primary":
        if r["role"] != "coordinator":
            text += ("\n\nYou are a primary session. The user talks to you directly. "
                     "Do the work and answer in the normal way. Do not use a task session result format.")
    else:
        with open(os.path.join(SKILL, "roles", "contract.md"), encoding="utf-8") as f:
            text += "\n\n" + f.read().strip()
    return text


def native_args(r, cfg, unattended, name, write=True, *, resources=None, prompt=None, extra=()):
    """Build the harness arguments. `extra`: the native arguments of the caller, which the caller adds itself.

    Default: no tool is removed, except the unused tools of Claude Code and, for read roles, the desktop
    tools of the computer-use module. The role prompt gives the order of preference.
    A native --disallowedTools in `extra` replaces the list of unused tools, and no other limit: Claude Code adds
    a second list to the first one, so the kit has to leave its own out.
    With strict: read roles lose the edit tools, and only Claude Code limits web roles to
    the MCP servers of the catalog. The catalog ships no MCP server; the machine file adds one.
    """
    if resources is None:
        resources = load_catalog()
    if write and prompt is None:
        prompt = system_prompt(r, cfg)
    sub = r["session"] == "subagent"
    strict = r.get("strict")
    if r["harness"] == "agy":
        # No prompt flag: the role prompt file goes in the first message (agy_first_message); agy_skip flags come via extra.
        write_prompt(name, prompt)
        a = ["--model", r["model"]] if r["model"] else []
        return a + (["--effort", r["effort"]] if r.get("effort") else [])
    if r["harness"] == "pi":
        a = []
        if r["model"]:
            provider, mid = r["model"].split("/", 1)
            a += ["--provider", provider, "--model", mid]
        if r["thinking"]:
            a += ["--thinking", r["thinking"]]
        excluded = [PI_DESKTOP_TOOLS] if r["access"] == "read" else []
        if r["access"] == "read" and sys.platform == "darwin":
            excluded.extend(PI_MACOS_DESKTOP_TOOLS)
        if strict:
            a += ["--no-skills", "--skill", SKILL, "--no-prompt-templates"]
            if r["access"] == "read":
                excluded = ["edit", "write", *excluded]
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
        if not any(arg.partition("=")[0] in ("--disallowedTools", "--disallowed-tools") for arg in extra):
            disallowed.append(CLAUDE_UNUSED_TOOLS if r["role"] == "coordinator" else CLAUDE_TASK_UNUSED_TOOLS)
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
    prompt_file = write_prompt(name, prompt)
    a += ["--append-system-prompt" if r["harness"] == "pi" else "--append-system-prompt-file", prompt_file]
    return a


def prompt_path(name):
    return os.path.join(STATE_DIR, "prompts", f"{name}.md")


def write_prompt(name, prompt):
    """Write the role prompt file of the agent and return its path. Herdr refuses arguments with line breaks."""
    prompt_file = prompt_path(name)
    if prompt is not None:
        os.makedirs(os.path.dirname(prompt_file), mode=0o700, exist_ok=True)
        with open(prompt_file, "w", encoding="utf-8") as f:
            f.write(prompt + "\n")
    return prompt_file


def agy_first_message(name, role, session):
    """Build the role-specific first message for an agy pane, explicit about coordinator vs task identity."""
    if role not in _common.ROLES:
        raise ValueError(f"unknown role for agy first message: {role!r}")
    if session not in ("primary", "subagent"):
        raise ValueError(f"unknown session for agy first message: {session!r}")
    if role == "coordinator" and session != "primary":
        raise ValueError("coordinator agy session must be primary")
    template = (AGY_FIRST_MESSAGE_COORDINATOR if role == "coordinator"
                else AGY_FIRST_MESSAGE_INTERACTIVE if session == "primary"
                else AGY_FIRST_MESSAGE_TASK)
    return template.format(path=prompt_path(name), role=role)


def send_agy_role_prompt(pane, name, out):
    """Send the first message of an agy pane through ask.py and wait for its turn. Exit when it does not end well.

    `out` is the JSON object of the ready pane; spawn.py prints it with the result of this turn. Before the wait,
    one flushed stderr line names the pane, so that a caller that stops spawn.py can still close the pane.
    """
    print(AGY_STARTED_PREFIX + json.dumps({"pane_id": pane, "name": name}), file=sys.stderr, flush=True)
    timeout = AGY_FIRST_SECONDS
    message = f"Request {uuid.uuid4().hex}. {agy_first_message(name, out['role'], out['session'])}"
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "ask.py"), pane, "--text", message,
                            "--timeout", str(timeout)], capture_output=True, text=True, timeout=timeout + 120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        why = (f"ask.py did not end in {timeout + 120} seconds" if isinstance(exc, subprocess.TimeoutExpired)
               else f"ask.py could not start: {exc}")
        p = None
    if p is not None:
        reply = _common.ask_reply(p.stdout or "")
        reply = "\n".join(line for line in reply.splitlines() if line.strip() != ASK_NO_BLOCK_NOTE).strip()
        if p.returncode == 0 and reply.strip("`*. ").casefold() == out["role"]:
            print(json.dumps(dict(out, role_prompt=prompt_path(name), first_reply=reply[:300])))
            return
        if p.returncode == exit_codes("ask")["blocked"]:
            print(json.dumps(dict(out, status="blocked", role_prompt=prompt_path(name))))
            print("The agent stopped at a question on its first message (the role prompt file). Read its screen, "
                  "show the question to the user, and wait for the decision.", file=sys.stderr)
            command = f"hc read {pane}" if out.get("backend") == "herdr-core" else f"herdr agent read {pane} --source visible"
            print_screen(lambda: p.stdout, command)
            sys.exit(EXIT["startup_question"])
        why = f"ask.py gave exit {p.returncode}" if p.returncode else "no fresh reply with the role name"
    print(json.dumps(dict(out, status="role prompt not confirmed", role_prompt=prompt_path(name))))
    detail = (p.stderr or p.stdout or "")[-300:] if p is not None else ""
    print(f"{why} on the first message of {pane}, the role prompt file; the pane stays "
          f"open. Read its screen before you send a task. {detail}".rstrip(), file=sys.stderr)
    sys.exit(EXIT["failed"])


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
    """Exit 2 when pi or claude has no model. agy starts with its own default model."""
    if not r["model"] and r["harness"] != "agy":
        fail(f"no model for the role {r['role']} and the harness {r['harness']}. Name one with --model <name>, "
             f"or add roles.{r['role']}.{r['harness']}.model to {models_path()} (models.example.json shows the shape). "
             "No pane was started.")


SPAWN_LOCK_SECONDS = 60


@contextlib.contextmanager
def creation_lock(backend, dry_run):
    """A dry run reserves nothing. A live launch releases the lock as soon as the pane has a name."""
    if dry_run:
        yield
        return
    try:
        folder = os.path.join(_common.STATE_DIR, "locks")
        with _common.locked_file(folder, f"spawn-{backend}.lock", f"{backend} pane creation lock", SPAWN_LOCK_SECONDS):
            yield
    except (_common.LedgerError, _common.HerdrListError) as exc:
        fail(f"{exc}. No pane was started.", EXIT["failed"])


def launch_in_progress(record):
    """On Herdr 1 reserve the name until spawn exits, at most the ten minutes delegate.py allows."""
    owner = record.get("launcher") if isinstance(record, dict) else None
    if not isinstance(owner, dict) or not isinstance(owner.get("pid"), int) or owner["pid"] <= 1:
        return False
    if not isinstance(created := record.get("created_at_epoch"), (int, float)) or not 0 <= time.time() - created <= 600:
        return False
    if owner.get("start") is not None or sys.platform == "darwin":
        return _common.process_alive(owner) is not False
    try:  # no recorded process start
        os.kill(owner["pid"], 0)
        return True
    except (OSError, OverflowError):
        return False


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


def place(r, me, cwd, workspace, starting, agents):
    """Return (pane_id, how, reused). Creates the tab or the split. See LAYOUT.md."""
    ws, role = me["workspace_id"], r["role"]
    role_tab = next((t for t in tabs(ws, strict=True) if t.get("label") == role), None)

    if role_tab is None:
        code, data, raw = herdr("tab", "create", "--workspace", ws, "--cwd", cwd, "--label", role, "--no-focus")
        if code != 0 or not data or error_code(data):
            fail(f"could not create the tab '{role}': {raw[:300]}", EXIT["failed"])
        place_role_tab(ws, data["result"]["tab"]["tab_id"], role)
        return data["result"]["root_pane"]["pane_id"], f"new tab '{role}'", False

    in_tab = [p for p in workspace if p["tab_id"] == role_tab["tab_id"]]
    if not in_tab:
        fail(f"could not find a pane to split in tab '{role}'", EXIT["failed"])
    if role == "coordinator":
        # A handoff: the next coordinator goes below the active coordinator.
        if me["tab_id"] == role_tab["tab_id"]:
            target = me["pane_id"]
        else:
            named = [(a.get("name") or "", a["pane_id"]) for a in agents
                     if a["pane_id"] in {p["pane_id"] for p in in_tab}]
            target = sorted(named)[-1][1] if named else in_tab[-1]["pane_id"]
        direction = "down"
    else:
        free = next((p for p in in_tab if p["pane_id"] not in starting and is_free_shell(p)), None)
        if free:
            return free["pane_id"], f"free pane in tab '{role}'", True
        rects = tab_rects(in_tab[0]["pane_id"])
        target = max(rects, key=lambda k: rects[k]["width"] * rects[k]["height"]) if rects else in_tab[-1]["pane_id"]
        direction = split_direction(rects[target]) if rects else "down"
    code, data, raw = herdr("pane", "split", "--pane", target, "--direction", direction, "--cwd", cwd, "--no-focus")
    if code != 0 or not data or error_code(data):
        fail(f"could not split pane {target}: {raw[:300]}", EXIT["failed"])
    return data["result"]["pane"]["pane_id"], f"split {direction} of {target} in tab '{role}'", False


def main():
    found = require_backend("spawn", core=True)
    _common.require_handoff_ready(found, "spawn")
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
    if opts["handoff_attempt"] is not None and (not opts["handoff_file"]
                                                or not re.fullmatch("[0-9a-f]{32}", opts["handoff_attempt"])):
        fail("--handoff-attempt needs an attempt ID and --handoff-file for a coordinator")
    if opts["account"] is not None and not opts["account"].strip():
        fail("--account is empty. Give an account (claude: 1, 2 or 3; a name of the model table: an account of its "
             "row), or leave --account out. No pane was started.")
    explicit_account = opts["account"] is not None
    load_table()  # one snapshot of the model table for the whole launch; a table that is not valid exits with 2
    opts = apply_table(opts)
    global PI_IDS
    PI_IDS = None
    if (TABLE and opts["harness"] == "pi" and any(row.get("limits", {}).get(opts["role"]) for row in TABLE["rows"])
            and any(arg.partition("=")[0] in ("--model", "--provider") for arg in extra)):
        PI_IDS = set()
    r, role_models = check_role_models(opts, cfg, app, extra)
    check_table_account(r, explicit_account)
    if native_model_args(extra, r["harness"]):
        r["native_model"] = True  # the pane record then does not know the model (watch.py); no value of the arguments
    if r["harness"] == "agy":
        refused = [x for x in extra if agy_refused(x)]
        if refused:
            fail(f"spawn.py starts agy only as an interactive session; it refuses {', '.join(refused)} after --.")
    if not os.path.isdir(opts["cwd"]):
        fail(f"cwd is not a directory: {opts['cwd']}")
    cwd = os.path.realpath(opts["cwd"])
    if opts["unattended"] and not (r["harness"] == "claude" and r["access"] == "write"):
        fail("--unattended applies only to claude with a write role")
    check_folder_trust(r, cwd)

    if role_models:
        r["role_models"] = role_models  # the launch output and the pane record name the role models in force
    if opts["handoff_file"] is not None:
        if opts["handoff_attempt"] is not None:
            r["handoff_attempt"] = opts["handoff_attempt"]
        r["handoff_file"] = os.path.realpath(opts["handoff_file"])  # the record of the new coordinator keeps it
        with open(opts["handoff_file"], encoding="utf-8", errors="replace") as f:
            if free_review.section_on(f.read()):
                r["free_review"] = free_review.carried()  # the successor gets the free review on (both backends)
    if not app:
        require_herdr_env()
        me = ensure_layout(quiet=False) if not opts["dry_run"] else ensure_layout_readonly()
        if not me:
            fail("could not read your pane from Herdr", EXIT["failed"])
    space_backend = "core" if app else "herdr1"
    space_id = app["labels"]["herdr.space"] if app else me.get("workspace_id")
    build = prepare_command(r, cfg, cwd, unattended=opts["unattended"], extra=extra, write=not opts["dry_run"],
                            backend=space_backend, space=space_id, interactive=opts["interactive"])
    if app:
        return spawn_in_app(app, r, opts, cwd, build)

    with creation_lock("herdr1", opts["dry_run"]):
        # Names span all workspaces, but placement stays in the caller's workspace.
        all_panes = [] if opts["dry_run"] else panes(None, strict=True)
        workspace = [p for p in all_panes if p["workspace_id"] == me["workspace_id"]]
        # Read reservations first: a launcher that exits during the read has already published its agent.
        starting = {p["pane_id"]: rec for p in all_panes if launch_in_progress(rec := read_record(p["pane_id"]))}
        # Placement uses the same list so no agent read can fail after we write the prompt.
        agents = live_agents() if opts["dry_run"] else live_agents(strict=True)
        name = make_name(me["workspace"], r["role"], [*starting.values(), *agents])
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name):
            fail(f"could not build a valid name from the workspace label: {name}", EXIT["failed"])
        label = pane_label(name, program(r), r["model"], r["thinking"])
        executable, args, _ = build(name)
        summary = dict(r, name=name, say=say_name(name), pane_label=label, tab=r["role"], cwd=cwd, workspace=me["workspace"],
                       executable=executable, session_env=session_env(r))
        if r["harness"] == "agy":
            summary["first_message"] = agy_first_message(name, r["role"], r["session"])

        print(model_message(r), file=sys.stderr)
        if opts["dry_run"]:
            shown = [x if len(x) < 100 else x[:60].replace("\n", " ") + f"... ({len(x)} chars)" for x in args]
            print(json.dumps(dict(summary, dry_run=True, command=[executable] + shown)))
            return

        pane, how, reused = place(r, me, cwd, workspace, starting, agents)
        herdr("pane", "rename", pane, label)
        write_record(pane, dict(summary, pane_id=pane, owner_pane_id=me["pane_id"], launcher=_common.this_process(),
                                workspace_id=me["workspace_id"], created_at_epoch=time.time()))

    if reused:
        herdr("pane", "run", pane, f"cd {json.dumps(cwd)} && clear")
        time.sleep(1)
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
        print("The agent stopped at a startup question (for example a login). "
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
    if r["harness"] == "agy":
        return send_agy_role_prompt(pane, name, out)
    print(json.dumps(out))


# ---------------------------------------------------------------------------
# The Herdr app (herdr-app): its panes are herdr-core terminals, and `hc` is the API.
# ---------------------------------------------------------------------------
APP_READY = ("idle", "done")


def app_tab(me, role):
    """The herdr.tab label of the new terminal and the placement text (core_role_tab)."""
    tab = core_role_tab(me["labels"], role)
    return tab, "the tab of the caller" if role == "coordinator" else f"the tab of the role '{role}'"


def launch_argv(r, executable, args, cwd, env=None):
    """The env, launcher and harness arguments that start an agent in a shell. `env`: these variables, not session_env."""
    setup = [f"{k}={v}" for k, v in (session_env(r) if env is None else env).items()]
    launcher = [executable]
    if cwd and os.path.isfile(os.path.join(cwd, ".credsync.json")):
        launcher = ["/bin/sh", os.path.join(HERE, "credsync-launch.sh"), executable]
    return ["env", *setup, *launcher, *args]


def native_pi_limit_conflict(r, extra):
    """A native override must not switch into or out of a limited model for this role."""
    flags = {}
    for i, arg in enumerate(extra):
        key, equals, value = arg.partition("=")
        if key not in ("--model", "--provider"):
            continue
        if not equals:
            value = extra[i + 1] if i + 1 < len(extra) else ""
        # Repeated or missing values make the switch ambiguous.
        flags[key] = "" if key in flags else value.strip().lower()
    if not flags:
        return False
    if r.get("limits"):
        return True
    limited = {mid for row in TABLE["rows"] if row.get("limits", {}).get(r["role"])
               for mid in model_table.row_ids(row)}
    if not limited:
        return False
    if not r.get("model") or any(not value or value.startswith(("-", "/")) or value.endswith("/")
                                 for value in flags.values()):
        return True

    # Pi can ignore --model=value or --provider=value, leaving only the other switch in effect.
    if len(flags) > 1 and any(key not in extra for key in flags):
        return True
    # Pi checks exact IDs before fuzzy display names. The listing has IDs but no display names.
    provider, original = r["model"].lower().split("/", 1)
    provider = flags.get("--provider", provider)
    model = flags.get("--model", original)
    prefix, slash, bare = model.partition("/")
    if slash and prefix.strip() == provider:
        model = bare.strip()
    return not PI_IDS or (provider, model) not in PI_IDS or f"{provider}/{model}" in limited


def build_command(r, cfg, name, cwd, *, unattended=False, extra=(), write=True,
                  backend=None, space=None, interactive=False):
    """Build (executable, args, argv) for a resolved agent launch.

    The catalog check comes first, so a bad catalog keeps its own error.
    `argv` is the `env ... <launcher> <args>` vector shared by spawn.py and role_set.py.
    """
    build = prepare_command(r, cfg, cwd, unattended=unattended, extra=extra, write=write,
                            backend=backend, space=space, interactive=interactive)
    return build(name)


def prepare_command(r, cfg, cwd, *, unattended, extra, write,
                    backend=None, space=None, interactive=False):
    """Check the model and render the prompt (which can probe URLs) before the name lock."""
    # Check after the role-model guard (exit 5). A native override must not switch into or out of a limited row.
    if r["harness"] == "pi" and TABLE and native_pi_limit_conflict(r, extra):
        fail("Pi token limits may apply. Give the model and provider in --model before --.")
    resources = load_catalog()  # a bad catalog keeps its own error before the missing-model check
    require_model(r)
    extra, _ = resolve_agy_skip(r, backend, space, cwd, extra, interactive=interactive)
    executable = pi_executable() if r["harness"] == "pi" else program(r)
    prompt = system_prompt(r, cfg) if write else None

    def build(name):
        args = native_args(r, cfg, unattended, name, write, resources=resources, prompt=prompt, extra=extra) + list(extra)
        return executable, args, launch_argv(r, executable, args, cwd)

    return build


def app_command(r, executable, args, cwd, env=None):
    """The program of the new terminal.

    herdr-core gives a new terminal its own environment, not the environment of the caller. An interactive
    shell of the user loads the same PATH and variables as a pane that the user opens by hand; then `env`
    sets the variables of a task session and starts the agent.
    """
    shell = os.environ.get("SHELL") or "/bin/sh"
    return [shell, "-ic", 'exec "$@"', shell, *launch_argv(r, executable, args, cwd, env)]


def terminal_run(name, cwd, labels, *options):
    """The `hc run` words, up to the program, that create the terminal of an agent."""
    run = ["run", "--json", "--bg", "--keep", "--outlive-parent", *options, *(["--name", name] if name else []), "--cwd", cwd]
    for key, value in labels.items():
        run += ["--label", f"{key}={value}"]
    return run


def terminal_record(address, data, record):
    """The pane record of the terminal `address`; `data` is the answer of its `hc run`."""
    created = data.get("created_ms")
    if not isinstance(created, int):
        state, term = core_get(address)
        created = term.get("created_ms") if state == "ok" else None
    return dict(record, pane_id=address, created_at_epoch=time.time(), created_ms=created)


def agy_ready_state(state, fresh, program):
    """(status, reason): "ready" with the status state, "wait" with what the terminal runs, or "failed" with the reason.

    Ready needs the agy app of herdr-core in `status.app` and the started program in `foreground`; a record with no
    foreground is not ready.
    """
    if state != "ok" or not isinstance(fresh, dict) or fresh.get("state") != "live":
        return "failed", "terminal is no longer available or the agent ended"
    status = fresh.get("status") if isinstance(fresh.get("status"), dict) else {}
    app, current = status.get("app"), status.get("state")
    fg = fresh.get("foreground") if isinstance(fresh.get("foreground"), dict) else {}
    argv = fg.get("argv") if isinstance(fg.get("argv"), list) else []
    names = {n for n in (fg.get("name"), argv[0] if argv else None) if isinstance(n, str) and n}
    runs_program = os.path.basename(program) in {os.path.basename(n) for n in names}
    is_agy = _common.CORE_APP_HARNESS.get(app) == "agy"
    if is_agy and runs_program and current in APP_READY:
        return "ready", current
    if is_agy and runs_program and current == "blocked":
        return "failed", "agy stopped at a question (for example folder trust); answer it in the terminal"
    shown = ", ".join(sorted(names)) or "no reported program"
    return "wait", f"the terminal runs {shown} (app {app or 'none'}, status {current or 'none'})"


def app_wait(address, seconds, agy=False):
    """Wait for the first status of the agent. Return its state, "exited", or None after the timeout."""
    end = time.time() + seconds
    while True:
        code, data, raw = hc("get", address, "--json", timeout=20)
        data = data if isinstance(data, dict) else {}
        if (code == 0 and data.get("state") not in (None, "live")) or _common.core_error_kind(data) == "not_found":
            return "exited"
        state = (data.get("status") or {}).get("state") if code == 0 else None
        if agy:
            ready, _ = agy_ready_state("ok" if code == 0 else "error", data, "agy")
            if ready != "ready" and not (ready == "failed" and state == "blocked"):
                state = None  # the shell or a stale report is not a ready agy
        if state in APP_READY or state == "blocked":
            return state
        if time.time() >= end:
            return state
        time.sleep(1)


def app_name(project, role, handoff, taken):
    """Choose from a fresh list of local terminals, also counting any name just refused by hc run."""
    code, data, raw = hc("ls", "--json", timeout=20)
    if code != 0 or not isinstance(data, dict):
        fail(f"could not list the herdr-core terminals: {raw[:300]}", EXIT["failed"])
    # Only the terminals of this machine: `hc ls` also lists other machines, whose names are not ours.
    local = [t for t in data.get("terminals") or [] if isinstance(t, dict) and core_local(t.get("address"))]
    if taken:
        local.append({"name": taken})
    if handoff:
        # A handoff: the first coordinator of a space has no terminal name (the core has no rename), so it
        # counts as number 1 and the new coordinator gets 2 or higher.
        local = local + [{"name": make_name(project, "coordinator", [])}]
    name = make_name(project, role, local)
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name):
        fail(f"could not build a valid name from the place of the pane: {name}", EXIT["failed"])
    return name


def spawn_in_app(me, r, opts, cwd, build):
    """Start the agent as a herdr-core terminal with the labels of the space and the tab."""
    project = core_project(me)
    handoff = r["role"] == "coordinator" and core_role(me) == "coordinator"
    tab, how = app_tab(me, r["role"])
    labels = {"herdr.space": me["labels"]["herdr.space"], "herdr.tab": tab, "herdr.seen": "0", "skill.role": r["role"]}
    if r["role"] != "coordinator":
        # The Herdr app names a NEW tab after this label and never renames a tab that exists (LAYOUT.md).
        labels["herdr.tab.name"] = r["role"]
    if r.get("handoff_attempt"):
        labels["skill.handoff"] = r["handoff_attempt"]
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
        # `<hc>t7 proj-worker-1 (claude-opus-5-6 medium) is blocked (permission). ...</hc>`. For agy the level in
        # force is its effort; a slug that carries the effort (`-high`) has none of its own.
        labels["agent.model"] = r["model"]
        level = r.get("effort") if r["harness"] == "agy" else r["thinking"]
        if level:
            labels["agent.thinking"] = level
    # hc run --bg creates the named terminal. The wait for its agent and all sends are outside the lock.
    with creation_lock("core", opts["dry_run"]):
        taken = None
        while True:
            name = app_name(project, r["role"], handoff, taken)
            executable, args, _ = build(name)
            summary = dict(r, name=name, say=say_name(name), pane_label=pane_label(name, program(r), r["model"], r["thinking"]),
                           tab=r["role"],
                           cwd=cwd, workspace=project, executable=executable, session_env=session_env(r), backend="herdr-core")
            if r["harness"] == "agy":
                summary["first_message"] = agy_first_message(name, r["role"], r["session"])
            command = app_command(r, executable, args, cwd)
            run = terminal_run(name, cwd, labels)
            if taken:
                print(f"spawn.py: name_taken for {taken}; retrying with {name}.", file=sys.stderr)
            else:
                print(model_message(r), file=sys.stderr)
            if opts["dry_run"]:
                shown = [x if len(x) < 100 else x[:60].replace("\n", " ") + f"... ({len(x)} chars)" for x in command]
                print(json.dumps(dict(summary, dry_run=True, command=["hc", *run, "--", *shown])))
                return
            code, data, raw = hc(*run, "--", *command, timeout=60)
            address = data.get("address") if isinstance(data, dict) else None
            if code == 0 and address:
                break
            if not taken and 0 < code < 124 and not address and _common.core_error_kind(data) == "name_taken":
                taken = name
                continue
            fail(f"hc run gave {address or 'no address'} for {name}. "
                 f"Look for {name} in `hc ls` before you try again. {raw[:400]}", EXIT["failed"])
    write_record(address, terminal_record(address, data, dict(summary, owner_pane_id=me["address"],
                                                              workspace_id=labels["herdr.space"])))
    state = app_wait(address, int(opts["start_timeout"]), agy=r["harness"] == "agy")
    if state == "exited":
        remove_record(address)
        fail(f"the agent ended at once; read its screen with `hc read {address}`", EXIT["failed"])
    out = dict(summary, pane_id=address, placement=how, status=state or "started")
    if state in APP_READY:
        if r["harness"] == "agy":
            return send_agy_role_prompt(address, name, out)
        print(json.dumps(out))
        return
    print(json.dumps(dict(out, status="blocked" if state == "blocked" else "no status yet")))
    print("The agent gave no ready status (for example a startup question such as a login). "
          f"Read it with `hc read {address}`, show a question to the user, and wait for the decision.", file=sys.stderr)
    print_screen(lambda: core_screen_shown(address, 40), f"hc read {address}")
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

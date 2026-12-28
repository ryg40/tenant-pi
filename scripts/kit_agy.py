#!/usr/bin/env python3
"""The kit component agy: rules, skills, hooks and the OpenViking parts of Antigravity CLI (agy) in ~/.gemini.

Usage:
  kit_agy.py plan   [--skill DIR]... [--artifactr] [--walkr] [--mcp-codemode PROFILE] [--gemini DIR]
  kit_agy.py apply  [--skill DIR]... [--artifactr] [--walkr] [--mcp-codemode PROFILE] [--gemini DIR]
  kit_agy.py remove [--gemini DIR]

--gemini is the agy user folder (default ~/.gemini). --skill names one skill folder of this kit (a folder with
SKILL.md); install.sh passes the kit skills of the chosen modules. --artifactr says that the module servr is
chosen. --walkr says that the module walkr is chosen (see Walkr links); no --skill folder may then have the name of a
Walkr skill. --mcp-codemode says that the module mcp-codemode is chosen, and names the Pi profile folder whose mcp.json
holds the upstream servers (see Codemode). The kit is the repository that holds this script.

Actions:
  plan    print one line for each action of apply, with the same words; change nothing
  apply   1. stop with one line and exit 0 when <gemini>/config is not a folder (agy never ran); create nothing
          2. link the rules style.md and tenant-kit.md of packages/agy/rules into <gemini>/config/rules/, and
             tenant-kit-artifactr.md only with --artifactr (else remove that link while it points into the kit);
             with the skill memory-search (not off, and its place the kit's link), also its rule memory-search.md of
             packages/memory-chain/agy-rules (else remove that link while it points into the kit); with the skill
             agent-mail by the same rule, its rule agent-mail.md of packages/agent-mail/agy-rules
          3. link each --skill folder as <gemini>/config/skills/<name>; always link the command skills of
             CORE_COMMAND_SKILLS (/plain, /ops-footer, /bash-mode) from packages/agy/skills/; when herdr is in the list, also
             link the command skills of HERDR_COMMAND_SKILLS from there; remove each link there that points into the
             kit and is not in the list. With --walkr, link the Walkr skills (see Walkr links); without it,
             remove the Walkr links of the kit. A skill that the off record names for agy gets no link (see Off
             record)
          4. set the hooks.json key tenant-kit: the kit command rules for run_command, the bash-mode hook for
             the tools of BASH_MODE_MATCHER, the PreInvocation hook of the notes of typed texts, and the Stop hook of
             the carried goal of a coordinator
          5. with the OpenViking Claude Code plugin only: the hooks.json key openviking, mcpServers.openviking in
             mcp_config.json and three read-only allow rules in antigravity-cli/settings.json. Without the plugin,
             remove the kit's own older ones and say so. With --mcp-codemode: the list file, mcpServers.codemode in
             the same edit of mcp_config.json and the one allow rule of codemode_read (see Codemode); without it,
             remove the kit's own codemode entry and rule
          6. the sandbox rules in permissions.allow of antigravity-cli/settings.json, by the chosen skills (see
             Sandbox rules); remove each rule of the record that is not wanted now (see Allow rules). In the same
             edit, set the key statusLine to the ops-footer status line of the kit (see Status line)
          7. run `herdr integration install antigravity-cli` when herdr is on PATH and --gemini is ~/.gemini
          8. warn when a shell start file holds the PATH line of the agy installer; change no shell file
  remove  delete the fixed names of the component while they are the kit's: the links in rules/ and skills/ that
          point into the kit, the Walkr links of the kit (see Walkr links), the hooks.json keys tenant-kit and
          openviking when each command points into the kit, mcpServers.openviking of the kit shape,
          mcpServers.codemode while it equals the entry of its record (see Codemode), each allow rule of the record
          (see Allow rules) and the key statusLine while it equals the value of its record (see Status line); the
          allow-rules record then holds an empty list, and the codemode and statusLine records null. Each other file,
          key and rule stays, also the codemode list file.

Codemode: the module mcp-codemode gives agy the kit MCP server packages/agy-codemode/server.mjs under the name
codemode. Its tool codemode_read runs a script that calls only the read-only tools of the list file; its tool codemode
runs each script, and agy asks the user each time. apply writes:
  - the list file <gemini>/config/tenant-kit-codemode.json with the defaults of CODEMODE_DEFAULTS, only when no file
    or link has that name: a list file of the user is never written. It names the servers of <profile>/mcp.json that a
    script reaches and, per server, the read-only tools.
  - mcpServers.codemode = {"command": "node", "args": [<server.mjs>, "--list", <list file>, "--mcp",
    <profile>/mcp.json]}. The record <gemini>/config/tenant-kit-codemode-entry.json, {"version": 1, "codemode":
    <object or null>}, holds the exact entry that the kit wrote and that is still there. An entry codemode is the
    kit's only when it equals that entry as JSON; with no record, no entry is the kit's. An entry codemode of the user
    (also one of the same shape) stays, with one `skipped:` line that names the clash, and the kit then writes no
    codemode entry and no codemode rule. The record is written after mcp_config.json, the same way and with the same
    refusals as the statusLine record (see Status line): a record that is a link, invalid JSON or of another shape
    gives one `skipped:` line, and the kit then writes and deletes no codemode entry and adds no codemode rule; the
    codemode rule goes when the allow-rules record holds it (see Allow rules).
  - the one allow rule mcp(codemode/codemode_read), by the rules of Allow rules. The kit never writes a rule for the
    tool codemode.
plan and apply report each entry of permissions.allow that lets agy run the tool codemode with no question with one
`warning:` line, while the module is chosen or mcp_config.json has an entry codemode; the kit deletes no such rule
of the user. The check takes each entry in one normal form (lower case, each white space removed) and reports
mcp(<server>) and mcp(<server>/<tool>) when <server> matches codemode and <tool> matches codemode as a glob pattern
(for example mcp(codemode), mcp(codemode/*), mcp(*/codemode), mcp(*), mcp(code*/*)). Other spellings that agy may
accept are not checked.
The server needs the node_modules of packages/agy-codemode (install.sh runs npm ci there when node cannot load the
two dependencies); without them, one `warning:` line.

Sandbox rules: the agy terminal sandbox hides ~/.config, the host processes and the network. The kit writes these
rules into permissions.allow, one group per line of the plan:
  --skill herdr    read_file(<config home>/herdr-skill), write_file(<state home>/herdr-skill), write_file(<herdr-core
                   runtime folder>), and command(python3 <dir>/<script>) for each script of HERDR_SCRIPTS, with <dir>
                   the real folder of the skill in the kit and the link <gemini>/config/skills/herdr/scripts
  --skill dummies  read_file(<config home>/dummies-skill), and command(python3 <dir>/page.py) and
                   command(python3 <dir>/state.py status) in the two kinds of path; no rule for state.py on, off, log
                   or format, because they change the state file
  --skill okknow   command(okknow read), command(okknow ls), command(okknow search)
  --skill heliumpublic  command(heliumpublic tab), get, snapshot, screenshot and open: the five allowed command
                   prefixes (tab also opens and closes a tab, open navigates, and screenshot writes a local file); no
                   rule for a click, a fill, eval or screen-task, so agy asks before them
  --skill memory-search  command(node <dir>/search.mjs) in the two kinds of path: the search command of the skill
  --skill agent-mail  command(python3 <home>/.local/share/tenant-pi/agent-mail/agent_mail.py check): the read-only
                   mail check of the rule agent-mail.md, by the full path of the command copy; send, claim,
                   reply, close and init keep the normal approval
<config home> is XDG_CONFIG_HOME when it is absolute, else ~/.config; <state home> is XDG_STATE_HOME when it is
absolute, else ~/.local/state. The herdr-core runtime folder is <XDG_RUNTIME_DIR>/herdr-core when XDG_RUNTIME_DIR is
absolute; on macOS with XDG_RUNTIME_DIR unset or empty it is <state home>/herdr-core; else the kit writes no such rule
and says so. On macOS that rule opens the whole herdr-core state folder (machines.json, the exec records, the files),
which is wider than the Linux runtime folder, because herdr-core keeps its sockets there.
The rules of a link path come only when that place is the kit's after the skills step: a link of the kit to the
skill folder of the kit (plan counts a free place and a kit link that apply sets). A skipped place gets no rule of a
link path and one line; the rules of the kit path stay.
A path is safe only when its text is absolute and holds only the characters A-Z a-z 0-9 . _ / + @ -; a rule with
another path is not written: one line `skipped: ...` for that path. With a home folder that is not absolute, the kit
writes no sandbox rule and says so. An entry of permissions.allow that is not a string stays in its place.

Allow rules: the record <gemini>/config/tenant-kit-allow-rules.json, {"version": 1, "rules": [...]}, holds each rule
(the three OpenViking rules, the sandbox rules and the codemode rule) that the kit itself put into permissions.allow
and that is still there. For each wanted rule, apply keeps a rule that is in the list and in the record; leaves a
rule that is in the list and not in the record (the user's; the kit never adopts a rule); and adds and records a rule
that is not in the list. apply deletes each rule of the record that is not wanted now; remove deletes each rule of
the record. A rule that is not in the record is never deleted, also when its text equals a rule of the kit; one line
names how many such entries the kit leaves. A rule of the record that is no longer in the list leaves the record. With no record file
(an older kit, or rules written by hand) the kit owns no rule. settings.json is written first and the record after
it, so a stopped run can leave a rule of the kit as the user's, never a rule of the user in the record. When the
edit of settings.json is skipped, the record stays as it is. A record that is a link, invalid JSON or of another
shape gives one `skipped:` line; the kit then owns no rule and adds no rule. The record is written with a temporary
file and os.replace (a new file gets 0600) and gets no backup.

Status line: the statusLine value of the kit is {"type": "command", "command": "node --no-warnings <script>",
"enabled": true, "padding": 0, "stack_with_default": false}, with <script> packages/agy/scripts/statusline-ops-footer.mjs
of the kit. The record <gemini>/config/tenant-kit-statusline.json, {"version": 1, "statusLine": <object or null>},
holds the exact value that the kit wrote. A statusLine is the kit's only when it equals that value as JSON, types included
(false is not 0); a statusLine of the same command with a change of the user (for example "enabled": false or another
key) is the
user's. apply sets the key when it is absent or the kit's (so a move of the clone updates the path) and records the
new value; a statusLine of the user stays, with one line `skipped: ...`, and permissions.allow still gets its rules.
remove deletes the key only when it is the kit's, and sets the statusLine of the record to null. The record is
written after settings.json, the same way as the allow-rules record and with the same refusals: a record that is a
link, invalid JSON or of another shape gives one `skipped:` line, and the kit then sets and deletes no statusLine.
The edits of permissions.allow and statusLine are one write of settings.json, so a run makes at most one backup of
it.

Off record: ~/.local/share/tenant-pi/skills-off.json (scripts/kit_skills_off.py) names the skills that the owner
turned off for agy on the Configuratr page of Servr. For each such skill of the list (a --skill folder or a command
skill), plan and apply print one line `off: ...`; apply adds no link and keeps the place as it is, also a link there.
An off herdr brings no herdr command skill, and an off skill gets no sandbox rule. An off memory-search also loses
its rule link memory-search.md. A missing record turns nothing off;
a bad record gives one `skipped:` line and turns nothing off.

Links: a free place gets a link; a broken link or a link into the kit is replaced; each other file, folder or link
stays byte-equal, with one line `skipped: ...`. A link is the kit's when its own target path (the first hop, not
the end of a chain of links) lies in the kit folder. The kit writes through no link below <gemini>.
Walkr links: the Walkr skills walkr, walkr-compare, walkr-feedback, walkr-wayfinder and walkr-grill-me of the kit are templates with {{...}}
placeholders. The Walkr setup (packages/walkr/src/setup.js) writes the rendered copies to ~/.agents/skills/<name>. With
--walkr, apply links <gemini>/config/skills/<name> to that copy, by the rules of Links. A link there is also the
kit's when its own target path is ~/.agents/skills/<the same name>, so apply keeps or replaces it and remove deletes
it for the three original names. For walkr-wayfinder and walkr-grill-me, apply records a new link by making a second
hard link to the symlink itself under config. Only that same link counts as kit-owned, even after its target disappears.
A copy with no SKILL.md gets no link and one line `walkr: ...` (plan says that apply links it when it exists),
and a Walkr link of the kit at that place is removed; the exit stays 0. With a home folder that is not absolute, the kit writes no Walkr link and says so.
JSON files: an absent or empty file counts as {}; a link, invalid JSON, or a container of the kit of the wrong type
is skipped with one line (mcpServers when the kit adds its entry; permissions and permissions.allow on each edit of
settings.json, also with no wanted rule, so that file then gets no statusLine change either); each other key and the
key order stay;
apply replaces a hooks.json key tenant-kit or openviking whose command is not in the kit and says so with one line
`replaced: ...`; the write goes through a temporary file and os.replace, keeps the file mode (a new file gets
0600) and writes the whole file again with an indent of two spaces; one backup <name>.bak-<UTC time> (with -2, -3,
... when that name exists; a backup never writes over a file) is made just before a write, and only when the
content changes.
The only existing file under <gemini>/antigravity-cli/ that the script reads or edits is settings.json, only for
permissions.allow and statusLine (it writes a backup and a temporary file beside it); it never writes the key model. The kit
never touches <gemini>/GEMINI.md and never reads the agy login.

Each `skipped:` line and each warning goes to standard output. Exit 0 when done or skipped, 2 for a usage error.
"""
import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import datetime  # noqa: E402
import fnmatch  # noqa: E402
import functools  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
import re  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

KIT = Path(__file__).resolve().parents[1]
if str(KIT) not in sys.path:
    sys.path.insert(0, str(KIT))
from scripts import kit_skills_off  # noqa: E402

PACKAGE = KIT / "packages" / "agy"
RULES = ("style.md", "tenant-kit.md")
ARTIFACTR_RULE = "tenant-kit-artifactr.md"
ALLOW = ("mcp(openviking/find)", "mcp(openviking/search)", "mcp(openviking/read)")
HERDR_SKILL = KIT / "packages" / "tenantext" / "skills" / "herdr"
DUMMIES_SKILL = KIT / "packages" / "tenantext" / "skills" / "coordinator-skills" / "dummies"
# The command-line scripts of the herdr skill that an agent pane runs. A rule command(<prefix>) of agy matches the
# words of the command literally, so each script needs its own rule; a folder rule would not match.
HERDR_SCRIPTS = ("init.py", "panes.py", "spawn.py", "ask.py", "last-reply.py", "close.py", "handoff.py",
                 "resources.py", "watch.py", "delegate.py", "free_review.py", "duty.py", "state_card.py",
                 "permissions.py", "open_sessions.py")
# The commands of the dummies skill that an agent pane runs outside the sandbox. The state check gets the word status
# in its rule, so the words on, off, log and format of state.py, which change the state file, keep the normal approval.
DUMMIES_COMMANDS = ("page.py", "state.py status")
# The command-line scripts of the herdr skill that get no rule. role_set.py is the Start helper of the Herdr app
# (herdr-role-set) and runs with no pane terminal. auto_approve.py turns the auto-approval of agy permission cards on
# with the words of the owner: in an agy pane it keeps the normal approval of agy (watch.py imports it, no command).
# agy_skip.py needs separate owner words for task and coordinator panes. In an agy pane it keeps the
# normal approval of agy (spawn.py imports it, no command).
# model_table.py changes the active account of the model table, which only the owner changes: in an agy pane it keeps
# the normal approval of agy (spawn.py imports it, no command).
# place.py (herdr-place) runs the free_check command of the local setting, so it keeps the normal approval of agy.
# move.py ends the agent of another pane, so it keeps the normal approval of agy.
# session_usage.py is the program of a timer (SESSION-USAGE.md of the skill); an agent pane does not run it.
HERDR_NOT_PANE = ("role_set.py", "auto_approve.py", "agy_skip.py", "model_table.py", "place.py", "session_usage.py", "move.py")
# The agy command skills of packages/agy/skills/ that belong to the herdr skill.
HERDR_COMMAND_SKILLS = ("handoff_coordinator", "spawn_agent", "free-review", "carried-goal")
# The agy command skills of packages/agy/skills/ of the core of the component: /plain, /ops-footer and /bash-mode. apply links them
# always, also with no --skill.
CORE_COMMAND_SKILLS = ("plain", "ops-footer", "bash-mode")
# The agy tools that the bash-mode hook checks: read_file and the tools of HARNESS_TOOLS.agy.removed in
# packages/tenantext/shared/bash-mode-rules.mjs. The hook denies a call only while /bash-mode is on.
BASH_MODE_MATCHER = "read_file|write_file|edit_file|search_web|grep_search|list_dir|read_url_content"
# The skills of the module walkr (SKILL_NAMES of packages/walkr/src/setup.js). Their kit folders are templates, so agy
# gets a link to the copy that the Walkr setup renders into ~/.agents/skills/<name>.
PLANNING_SKILLS = ("walkr-wayfinder", "walkr-grill-me")
WALKR_SKILLS = ("walkr", "walkr-compare", "walkr-feedback") + PLANNING_SKILLS
OKKNOW_RULES = ("command(okknow read)", "command(okknow ls)", "command(okknow search)")
HELIUMPUBLIC_RULES = tuple("command(heliumpublic " + name + ")" for name in ("tab", "get", "snapshot", "screenshot", "open"))
# The agy skill and rule of the module memory-search; the rule links only with the skill.
MEMORY_SEARCH_SKILL = KIT / "packages" / "memory-chain" / "agy-skills" / "memory-search"
MEMORY_SEARCH_RULE = KIT / "packages" / "memory-chain" / "agy-rules" / "memory-search.md"
# The skill and rule of the module agent-mail; the rule links only with the skill, as the rule of memory-search.
AGENT_MAIL_SKILL = KIT / "packages" / "agent-mail" / "skills" / "agent-mail"
AGENT_MAIL_RULE = KIT / "packages" / "agent-mail" / "agy-rules" / "agent-mail.md"
# The mail check reaches the tracker, so it runs outside the sandbox; it only reads. The rule names the command copy
# of install.sh by its full path, so it does not depend on ~/.local/bin in PATH (sandbox_groups adds the home).
AGENT_MAIL_COPY = Path(".local", "share", "tenant-pi", "agent-mail", "agent_mail.py")
SANDBOX_SKILLS = ("herdr", "dummies", "okknow", "heliumpublic", "memory-search", "agent-mail")
CLAUDE_PLUGINS = Path(".claude", "plugins")
PLUGIN_CACHE = CLAUDE_PLUGINS / "cache" / "openviking" / "openviking-memory"
OV_MARKETPLACE = "openviking"
OV_PLUGIN_NAME = "openviking-memory"
OV_PLUGIN_ID = OV_PLUGIN_NAME + "@" + OV_MARKETPLACE
PLUGIN_MODULE_DIRS = (Path("lib"), Path("scripts", "shared"))
# The hook loader needs one complete module set. The pending queue is optional.
REQUIRED_PLUGIN_MODULES = (
    "agent-hook-runtime.mjs",
    "session-model.mjs",
    "capture-utils.mjs",
    "input-filters.mjs",
)
PROXY = Path("servers", "mcp-proxy.mjs")
# The OpenViking hooks: (event, file, timeout in seconds).
OV_HOOKS = (("SessionStart", "openviking-session-start.mjs", 20),
            ("PreInvocation", "openviking-prompt-recall.mjs", 20),
            ("Stop", "openviking-capture.mjs", 30))
STATUSLINE_SCRIPT = PACKAGE / "scripts" / "statusline-ops-footer.mjs"
# The codemode server of the module mcp-codemode (see Codemode).
CODEMODE_PACKAGE = KIT / "packages" / "agy-codemode"
CODEMODE_SERVER = "codemode"
CODEMODE_SCRIPT = Path("packages", "agy-codemode", "server.mjs")
CODEMODE_TOOL = "codemode"
CODEMODE_RULE = "mcp(codemode/codemode_read)"
CODEMODE_LIST = "tenant-kit-codemode.json"
CODEMODE_RECORD = "tenant-kit-codemode-entry.json"
# An allow entry in the normal form of open_codemode_rules: mcp(<server>) or mcp(<server>/<tool>). An answer 3 on the
# card of a codemode call writes mcp(codemode/codemode).
MCP_RULE = re.compile(r"mcp\(([^/()]*)(?:/([^()]*))?\)")
# The defaults of the list file: the servers okknow, donsetch and grep, and their tools that only read.
CODEMODE_DEFAULTS = {
    "version": 1,
    "servers": ["okknow", "donsetch", "grep"],
    "readOnly": {
        "okknow": ["search", "audit", "links", "history"],
        "donsetch": ["web_fetch", "web_search"],
        "grep": ["searchGitHub"],
    },
}
# The installed dependencies that the server imports.
CODEMODE_DEPENDENCIES = ("@earendil-works/pi-codemode", "@earendil-works/pi-mcp")
INSTALLER_MARK = "# Added by Antigravity CLI installer"
SHELL_FILES = (".bashrc", ".bash_profile", ".zshrc", ".zprofile")


class Usage(Exception):
    """A usage error: one line on standard error, exit 2."""


class Skip(Exception):
    """A JSON change that the kit refuses: one line `skipped: <path> <reason>`, and no write into that file."""


def in_kit(path):
    """True when the path text lies in this kit folder. No link is followed."""
    return Path(os.path.abspath(path)).is_relative_to(KIT)


def first_hop(link):
    """The target path of the link itself, as an absolute path; the end of a chain of links is not read."""
    return os.path.abspath(os.path.join(os.path.dirname(link), os.readlink(link)))


def is_kit_link(path):
    """True when path is a link whose own target lies in this kit (a broken link too)."""
    return path.is_symlink() and in_kit(first_hop(path))


def walkr_copy(home, name):
    """The rendered copy of a Walkr skill that the Walkr setup writes: ~/.agents/skills/<name>."""
    return home / ".agents" / "skills" / name


def planning_link_record(path):
    return path.parent.parent / (".kit-agy-link-" + path.name)


def is_walkr_link(path, home):
    """Check the first hop, and for planning skills require the symlink inode saved at creation."""
    if (path.name not in WALKR_SKILLS or not path.is_symlink()
            or first_hop(path) != os.path.abspath(walkr_copy(home, path.name))):
        return False
    if path.name in PLANNING_SKILLS:
        record = planning_link_record(path)
        return record.is_symlink() and os.path.samestat(record.lstat(), path.lstat())
    return True


def node_command(path):
    text = str(path)
    return "node " + ("'" + text + "'" if "'" not in text else shlex.quote(text))


def same_json(a, b):
    """JSON equality that also compares the types: in Python False == 0 and True == 1, in JSON they differ."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same_json(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same_json(x, y) for x, y in zip(a, b))
    return a == b


def is_version_1(data):
    """True for a record of version 1; the bool true is not the number 1."""
    return isinstance(data, dict) and type(data.get("version")) is int and data["version"] == 1


def statusline_value():
    """The statusLine value that apply writes: the ops-footer status line of the kit."""
    return {"type": "command", "command": node_command(STATUSLINE_SCRIPT).replace("node ", "node --no-warnings ", 1),
            "enabled": True, "padding": 0, "stack_with_default": False}


def hook_entry(path, timeout):
    return [{"type": "command", "command": node_command(path), "timeout": timeout}]


def kit_hooks_key():
    return {
        "PreToolUse": [{"matcher": "run_command",
                        "hooks": hook_entry(PACKAGE / "hooks" / "pre-tool-use.mjs", 10)},
                       {"matcher": BASH_MODE_MATCHER,
                        "hooks": hook_entry(PACKAGE / "hooks" / "bash-mode.mjs", 10)}],
        "SessionStart": [*hook_entry(PACKAGE / "hooks" / "travelr-job.mjs", 10),
                         *hook_entry(PACKAGE / "hooks" / "coordinator-start.mjs", 5)],
        "PreInvocation": hook_entry(PACKAGE / "hooks" / "duty-word.mjs", 5),
        "Stop": hook_entry(PACKAGE / "hooks" / "goal-carry.mjs", 15),
    }


def ov_hooks_key():
    return {event: hook_entry(PACKAGE / "hooks" / name, timeout) for event, name, timeout in OV_HOOKS}


def commands_of(value):
    """Each command string of a hooks.json key, or None when the key has another form."""
    found = []
    if not isinstance(value, dict):
        return None
    for entries in value.values():
        if not isinstance(entries, list):
            return None
        for entry in entries:
            if not isinstance(entry, dict):
                return None
            # A matcher entry holds its handlers in "hooks"; an event entry is one handler itself.
            inner = entry["hooks"] if "hooks" in entry else [entry]
            if not isinstance(inner, list):
                return None
            for hook in inner:
                if not isinstance(hook, dict) or not isinstance(hook.get("command"), str):
                    return None
                found.append(hook["command"])
    return found


def is_kit_key(value):
    """True when each command of a hooks.json key runs a file of this kit."""
    commands = commands_of(value)
    if not commands:
        return False
    for command in commands:
        try:
            words = shlex.split(command)
        except ValueError:
            return False
        if len(words) != 2 or words[0] != "node" or not in_kit(words[1]):
            return False
    return True


def is_kit_mcp(value):
    """True when an mcpServers entry has the shape that apply writes."""
    return (isinstance(value, dict) and set(value) == {"command", "args"} and value["command"] == "node"
            and isinstance(value["args"], list) and len(value["args"]) == 1 and isinstance(value["args"][0], str)
            and value["args"][0].endswith("/" + PROXY.as_posix()))


def codemode_entry(list_file, profile):
    """The mcpServers.codemode value that apply writes."""
    return {"command": "node", "args": [str(KIT / CODEMODE_SCRIPT), "--list", str(list_file), "--mcp",
                                        str(profile / "mcp.json")]}


def opens_codemode(rule):
    """True when an allow entry lets agy run the tool codemode with no question. The entry is taken in one normal
    form (lower case, each white space removed); a rule for the whole server (mcp(<server>)) counts, and each place
    is a glob pattern."""
    match = MCP_RULE.fullmatch(re.sub(r"\s+", "", rule).lower())
    if not match:
        return False
    server, tool = match.group(1), match.group(2)
    return fnmatch.fnmatchcase(CODEMODE_SERVER, server) and (tool is None or fnmatch.fnmatchcase(CODEMODE_TOOL, tool))


def open_codemode_rules(allow):
    """The entries of permissions.allow that let agy run the tool codemode with no question."""
    return [rule for rule in allow if isinstance(rule, str) and opens_codemode(rule)] if isinstance(allow, list) else []


def version_parts(name):
    """The number at the start of each part of a version name; a part without one counts as 0."""
    parts = []
    for part in re.split(r"[.-]", name):
        digits = re.match(r"[0-9]+", part)
        parts.append(int(digits.group()) if digits else 0)
    return parts


def compare_versions(a, b):
    """The version order of the plugin folders, the same as compareVersions in packages/agy/hooks/openviking-lib.mjs:
    compare the parts as numbers, pad the shorter list with zeros, and order equal versions by their name text."""
    pa, pb = version_parts(a), version_parts(b)
    width = max(len(pa), len(pb))
    pa, pb = pa + [0] * (width - len(pa)), pb + [0] * (width - len(pb))
    if pa != pb:
        return -1 if pa < pb else 1
    return (a > b) - (a < b)


def _read_json_file(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _is_path_source(value):
    if not isinstance(value, str):
        return False
    trimmed = value.strip()
    return bool(trimmed) and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", trimmed)


def plugin_module_dir(root):
    """The OpenViking hook module folder (lib/ for 1.x or scripts/shared/ for 0.x) when all required modules exist."""
    for rel in PLUGIN_MODULE_DIRS:
        folder = root / rel
        if all((folder / name).is_file() for name in REQUIRED_PLUGIN_MODULES):
            return folder
    return None


def plugin_missing_parts(root):
    """The missing MCP proxy or required hook modules of a candidate plugin folder; empty when complete."""
    missing = []
    if not (root / PROXY).is_file():
        missing.append(PROXY.as_posix())
    if plugin_module_dir(root) is None:
        existing = []
        for rel in PLUGIN_MODULE_DIRS:
            folder = root / rel
            if folder.is_dir():
                absent = [name for name in REQUIRED_PLUGIN_MODULES if not (folder / name).is_file()]
                existing.append((rel.as_posix(), absent))
        if len(existing) == 1 and existing[0][1]:
            missing.append(", ".join(existing[0][1]) + " in " + existing[0][0] + "/")
        else:
            missing.append("required hook modules in lib/ or scripts/shared/")
    return missing


def _marketplace_plugin_roots(home):
    plugins_dir = home / CLAUDE_PLUGINS
    known = _read_json_file(plugins_dir / "known_marketplaces.json")
    installed = _read_json_file(plugins_dir / "installed_plugins.json")
    raw_installed = (installed.get("plugins", {}).get(OV_PLUGIN_ID)
                     if isinstance(installed, dict) and isinstance(installed.get("plugins"), dict) else None)
    installed_entries = [entry for entry in (raw_installed if isinstance(raw_installed, list) else ())
                         if isinstance(entry, dict)]
    installed_entries.sort(key=functools.cmp_to_key(
        lambda a, b: compare_versions(str(b.get("version") or ""), str(a.get("version") or ""))))

    roots = []
    market = known.get(OV_MARKETPLACE) if isinstance(known, dict) else None
    if (isinstance(market, dict) and isinstance(market.get("source"), dict)
            and market["source"].get("source") == "directory"):
        raw_dir = ((market["source"].get("path") if isinstance(market["source"].get("path"), str) else "").strip()
                   or (market.get("installLocation") if isinstance(market.get("installLocation"), str) else "").strip())
        if raw_dir and os.path.isabs(raw_dir):
            market_dir = Path(os.path.abspath(raw_dir))
            manifest = _read_json_file(market_dir / ".claude-plugin" / "marketplace.json")
            manifest_plugins = (manifest.get("plugins")
                                if isinstance(manifest, dict) and isinstance(manifest.get("plugins"), list) else [])
            before = len(roots)
            for entry in manifest_plugins:
                if not isinstance(entry, dict) or entry.get("name") != OV_PLUGIN_NAME:
                    continue
                src = entry.get("source")
                if _is_path_source(src):
                    roots.append(Path(os.path.abspath(os.path.join(market_dir, src.strip()))))
                elif isinstance(src, dict) and src.get("source") == "directory" and _is_path_source(src.get("path")):
                    roots.append(Path(os.path.abspath(os.path.join(market_dir, src["path"].strip()))))
            if len(roots) == before:
                for entry in installed_entries:
                    decl = entry.get("entryDeclarations")
                    rel_source = decl.get("relativeSource") if isinstance(decl, dict) else None
                    if _is_path_source(rel_source):
                        roots.append(Path(os.path.abspath(os.path.join(market_dir, rel_source.strip()))))

    cache_base = Path(os.path.abspath(home / PLUGIN_CACHE))
    for entry in installed_entries:
        raw_path = entry.get("installPath")
        if not isinstance(raw_path, str) or not raw_path.strip() or not os.path.isabs(raw_path.strip()):
            continue
        install_path = Path(os.path.abspath(raw_path.strip()))
        if not install_path.is_relative_to(cache_base):
            roots.append(install_path)
    return roots


def _cache_plugin_roots(home):
    base = home / PLUGIN_CACHE
    try:
        versions = sorted((p.name for p in base.iterdir() if p.is_dir()),
                          key=functools.cmp_to_key(compare_versions), reverse=True)
    except OSError:
        return []
    return [Path(os.path.abspath(base / version)) for version in versions]


def resolve_plugin(home):
    """The first complete OpenViking Claude Code plugin folder and any incomplete candidates skipped before it.

    Checks in priority order:
      1. AGY_OV_PLUGIN_ROOT when set (explicit override; does not fall back if incomplete)
      2. the in-place directory source from Claude Code's openviking marketplace / installed plugins metadata
      3. cache versions under ~/.claude/plugins/cache/openviking/openviking-memory/ from newest to oldest
    """
    override = (os.environ.get("AGY_OV_PLUGIN_ROOT") or "").strip()
    if override:
        root = Path(os.path.abspath(override))
        missing = plugin_missing_parts(root)
        return (root, []) if not missing else (None, [(root, missing)])
    seen = set()
    candidates = []
    for candidate in _marketplace_plugin_roots(home) + _cache_plugin_roots(home):
        if candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)
    rejected = []
    for candidate in candidates:
        missing = plugin_missing_parts(candidate)
        if not missing:
            return candidate, rejected
        rejected.append((candidate, missing))
    return None, rejected


def plugin_root(home):
    """The OpenViking Claude Code plugin folder with its MCP proxy and required hook modules, or None."""
    return resolve_plugin(home)[0]


def base_dir(env, name, fallback):
    """The folder in the variable name when its value is absolute, else fallback. The scripts of the skills use the
    same rule (dummies_lib.config_dir); a relative value names a place below the current folder."""
    value = env.get(name) or ""
    return Path(value) if os.path.isabs(value) else fallback


SAFE_PATH = re.compile(r"[A-Za-z0-9._/+@-]+")


def unsafe(path):
    """True unless the path text is absolute and holds only the characters of SAFE_PATH: a space, a bracket, a quote,
    a glob character and a line break could end or change a rule or the command of the agent."""
    text = str(path)
    return not (os.path.isabs(text) and SAFE_PATH.fullmatch(text))


def herdr_core_runtime(state_home, env, platform=None):
    """The herdr-core runtime folder, or None when no rule can be written.

    Matches herdr-core (platform::unix::endpoints): <XDG_RUNTIME_DIR>/herdr-core when XDG_RUNTIME_DIR is set and
    absolute; on macOS with XDG_RUNTIME_DIR unset or empty, <state_home>/herdr-core (where herdr-core puts its session
    folders and sockets when /run/user/<uid> is absent). A non-empty relative XDG_RUNTIME_DIR gives None."""
    raw = env.get("XDG_RUNTIME_DIR") or ""
    if raw:
        return Path(raw) / "herdr-core" if os.path.isabs(raw) else None
    if (sys.platform if platform is None else platform) == "darwin":
        return state_home / "herdr-core"
    return None


def sandbox_groups(home, gemini, env, platform=None):
    """The sandbox rules of the kit: {skill: [(label, [(rule, path), ...]), ...]}, and the notes without a rule.

    Each rule comes with the path that it holds (None for a rule without a path)."""
    config_home = base_dir(env, "XDG_CONFIG_HOME", home / ".config")
    state_home = base_dir(env, "XDG_STATE_HOME", home / ".local" / "state")
    runtime = herdr_core_runtime(state_home, env, platform)
    link = gemini / "config" / "skills"

    def commands(folders, scripts):
        # The path of a rule is the derived folder: one bad folder gives one skipped line.
        return [("command(python3 " + str(folder / script) + ")", folder) for folder in folders for script in scripts]

    notes = []
    herdr = [("herdr mounts", [("read_file(" + str(config_home / "herdr-skill") + ")", config_home / "herdr-skill"),
                               ("write_file(" + str(state_home / "herdr-skill") + ")", state_home / "herdr-skill")])]
    if runtime is not None:
        herdr.append(("herdr-core runtime mount", [("write_file(" + str(runtime) + ")", runtime)]))
    else:
        notes.append("sandbox: no absolute XDG_RUNTIME_DIR; no mount rule for the herdr-core runtime folder, so hc "
                     "does not reach herdr-core inside the sandbox")
    herdr.append(("herdr scripts (command, outside the sandbox)",
                  commands((link / "herdr" / "scripts", HERDR_SKILL / "scripts"), HERDR_SCRIPTS)))
    dummies = [("dummies mount", [("read_file(" + str(config_home / "dummies-skill") + ")",
                                   config_home / "dummies-skill")]),
               ("dummies page.py and state.py status (command, outside the sandbox)",
                commands((link / "dummies" / "scripts", DUMMIES_SKILL / "scripts"), DUMMIES_COMMANDS))]
    okknow = [("okknow read ls search (command, outside the sandbox)", [(rule, None) for rule in OKKNOW_RULES])]
    heliumpublic = [("heliumpublic tab get snapshot screenshot open (command, outside the sandbox)", [(rule, None) for rule in HELIUMPUBLIC_RULES])]
    memory = [("memory-search search.mjs (command, outside the sandbox)",
               [("command(node " + str(folder / "search.mjs") + ")", folder)
                for folder in (link / "memory-search" / "scripts", MEMORY_SEARCH_SKILL / "scripts")])]
    mail = [("agent-mail check (command, outside the sandbox)",
             [("command(python3 " + str(home / AGENT_MAIL_COPY) + " check)", home / AGENT_MAIL_COPY)])]
    return {"herdr": herdr, "dummies": dummies, "okknow": okknow, "heliumpublic": heliumpublic,
            "memory-search": memory, "agent-mail": mail}, notes


RECORD = "tenant-kit-allow-rules.json"
STATUSLINE_RECORD = "tenant-kit-statusline.json"


def kit_rule_texts(groups):
    """Each allow rule text that the kit can write for the current paths: the three OpenViking rules and each
    sandbox rule of the six skills. The kit uses it only to count the entries of the user with such a text."""
    return set(ALLOW) | {CODEMODE_RULE} | {rule for skill in groups.values() for _, rules in skill
                                           for rule, path in rules if path is None or not unsafe(path)}


def link_place(gemini, name):
    """The link place of a kit skill: <gemini>/config/skills/<name>."""
    return gemini / "config" / "skills" / name


def kit_place(gemini, dest, src):
    """True when dest is the kit's link to the skill folder src after the skills step. The same decision for plan
    and apply: a link with the target src, or a place that link() sets (a free place, a kit link, a broken link);
    never a place below a link or a file on the way."""
    current = gemini
    for part in dest.parent.relative_to(gemini).parts:
        current = current / part
        if current.is_symlink() or (current.exists() and not current.is_dir()):
            return False
    if dest.is_symlink():
        # link() keeps its own link, and replaces a kit link and a broken link.
        return os.readlink(dest) == str(src) or is_kit_link(dest) or not dest.exists()
    return not dest.exists()


def utc_stamp():
    """The time part of a backup name: UTC, one second resolution."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class Run:
    def __init__(self, gemini, home, dry):
        self.gemini = gemini
        self.home = home
        self.dry = dry
        self.config = gemini / "config"
        self.record = self.config / RECORD
        self.statusline_record = self.config / STATUSLINE_RECORD
        self.codemode_record = self.config / CODEMODE_RECORD
        self.stamp = utc_stamp()

    def say(self, line):
        print(line, flush=True)

    def safe_dir(self, path, create):
        """True when path is a real folder below <gemini> (no link on the way); create it when asked."""
        rel = path.relative_to(self.gemini)
        current = self.gemini
        for part in rel.parts:
            current = current / part
            if current.is_symlink():
                self.say("skipped: " + str(current) + " is a link; the kit writes nothing through it")
                return False
            if current.exists() and not current.is_dir():
                self.say("skipped: " + str(current) + " is not a folder")
                return False
        if not path.is_dir():
            if not create:
                return False
            self.say("mkdir: " + str(path))
            if not self.dry:
                path.mkdir(parents=True)
        return True

    # Links ------------------------------------------------------------------------------------------------------

    def link(self, src, dest, owned=is_kit_link):
        if dest.is_symlink() and os.readlink(dest) == str(src):
            return
        if dest.is_symlink() and dest.exists() and not owned(dest):
            self.say("skipped: " + str(dest) + " links to another place: " + os.readlink(dest))
            return
        if not dest.is_symlink() and dest.exists():
            self.say("skipped: " + str(dest) + " exists and is not a link")
            return
        self.say("link: " + str(dest) + " -> " + str(src))
        if self.dry:
            return
        tmp = dest.parent / (".kit-agy-" + dest.name + "." + str(os.getpid()))
        os.symlink(src, tmp)
        os.replace(tmp, dest)

    def unlink_kit(self, dest, owned=is_kit_link):
        if owned(dest):
            self.say("unlink: " + str(dest))
            if not self.dry:
                if dest.name in PLANNING_SKILLS and is_walkr_link(dest, self.home):
                    planning_link_record(dest).unlink()
                dest.unlink()

    def clear_orphan_record(self, dest):
        record = planning_link_record(dest)
        if (record.is_symlink() and first_hop(record) == os.path.abspath(walkr_copy(self.home, dest.name))
                and not (dest.is_symlink() and os.path.samestat(dest.lstat(), record.lstat()))):
            self.say("unlink: " + str(record))
            if not self.dry:
                record.unlink()
            return True
        return False

    def is_own_walkr(self, dest):
        """A link at a Walkr place that the kit may replace or delete: a link into the kit or a Walkr link."""
        return is_kit_link(dest) or is_walkr_link(dest, self.home)

    def rules(self, artifactr, memory_search=False, agent_mail=False):
        folder = self.config / "rules"
        if not self.safe_dir(folder, create=True):
            return
        for name in RULES + ((ARTIFACTR_RULE,) if artifactr else ()):
            self.link(PACKAGE / "rules" / name, folder / name)
        if not artifactr:
            self.unlink_kit(folder / ARTIFACTR_RULE)
        if memory_search:
            self.link(MEMORY_SEARCH_RULE, folder / MEMORY_SEARCH_RULE.name)
        else:
            self.unlink_kit(folder / MEMORY_SEARCH_RULE.name)
        if agent_mail:
            self.link(AGENT_MAIL_RULE, folder / AGENT_MAIL_RULE.name)
        else:
            self.unlink_kit(folder / AGENT_MAIL_RULE.name)

    def skills(self, skills, walkr, off=frozenset()):
        folder = self.config / "skills"
        if not self.safe_dir(folder, create=True):
            return
        wanted = list(skills) + [PACKAGE / "skills" / name for name in CORE_COMMAND_SKILLS]
        herdr = skill_src(skills, "herdr")
        if herdr is not None and herdr.name not in off:
            # The command skills read files of the herdr link, so they come only when that place is the kit's.
            if kit_place(self.gemini, folder / "herdr", herdr):
                wanted += [PACKAGE / "skills" / name for name in HERDR_COMMAND_SKILLS]
            else:
                self.say("skipped: the command skills " + ", ".join(HERDR_COMMAND_SKILLS) + ": the place "
                         + str(folder / "herdr") + " is not the kit's link")
        # An off skill stays in names, so its place stays as it is.
        names = {skill.name for skill in wanted}
        for skill in wanted:
            if skill.name in off:
                self.say("off: " + str(folder / skill.name) + " (turned off for agy in "
                         + str(kit_skills_off.path(self.home)) + "); no link")
                continue
            self.link(skill, folder / skill.name)
        for entry in sorted(folder.iterdir()) if folder.is_dir() else ():
            if entry.name not in names:
                self.unlink_kit(entry)
        if walkr and not self.home.is_absolute():
            self.say("skipped: walkr links: the home folder " + repr(str(self.home)) + " is not absolute; the kit "
                     "writes no Walkr link")
            walkr = False
        for name in WALKR_SKILLS:
            dest, copy = folder / name, walkr_copy(self.home, name)
            orphan = name in PLANNING_SKILLS and self.clear_orphan_record(dest)
            if walkr and (copy / "SKILL.md").is_file():
                if name in PLANNING_SKILLS:
                    if dest.is_symlink() and first_hop(dest) == os.path.abspath(copy):
                        continue  # Never adopt an existing link.
                    record = planning_link_record(dest)
                    if not orphan and os.path.lexists(record):
                        self.say("skipped: existing Walkr link record " + str(record))
                        continue
                    self.link(copy, dest, owned=self.is_own_walkr)
                    if not self.dry and dest.is_symlink() and os.readlink(dest) == str(copy):
                        os.link(dest, record, follow_symlinks=False)
                else:
                    self.link(copy, dest, owned=self.is_own_walkr)
                continue
            if walkr and self.dry:
                # install.sh runs the Walkr setup after its plan and before the agy step, so apply can find the copy.
                self.say("walkr: no rendered copy " + str(copy / "SKILL.md") + " yet; apply links " + str(dest)
                         + " when it exists (install.sh writes it in the walkr step, before the agy step)")
            elif walkr:
                self.say("walkr: no rendered copy " + str(copy / "SKILL.md") + ", so no link " + str(dest) + "; the "
                         "Walkr setup of install.sh --with walkr writes the copy")
            # Without the module walkr or its copy: no Walkr link of the kit stays.
            self.unlink_kit(dest, owned=lambda path: is_walkr_link(path, self.home))

    # JSON files -------------------------------------------------------------------------------------------------

    def edit_json(self, path, change):
        """Apply change(data) to a JSON object file; write only when the content differs.

        True when the file has the change (or needs none), False when the file is skipped."""
        if path.is_symlink():
            self.say("skipped: " + str(path) + " is a link; the kit writes nothing through it")
            return False
        try:
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            data = json.loads(text) if text.strip() else {}
        except (OSError, ValueError, UnicodeDecodeError):
            self.say("skipped: " + str(path) + " is not valid JSON; the kit changes nothing in it")
            return False
        if not isinstance(data, dict):
            self.say("skipped: " + str(path) + " is not a JSON object; the kit changes nothing in it")
            return False
        try:
            new = change(json.loads(json.dumps(data)), path)
        except Skip as refusal:
            self.say("skipped: " + str(path) + " " + str(refusal) + "; the kit changes nothing in it")
            return False
        if same_json(new, data):
            return True
        exists = path.exists()
        self.say("write: " + str(path))
        if exists:
            self.say("backup: " + str(self.backup(path)))
        self.write_json(path, new, exists)
        return True

    def write_json(self, path, new, exists):
        """Write the JSON value through a temporary file and os.replace; keep the mode, 0600 for a new file."""
        if self.dry:
            return
        mode = stat.S_IMODE(path.stat().st_mode) if exists else 0o600
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(new, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    def backup(self, path):
        """Copy path to the first free name <name>.bak-<stamp>, -2, -3, ...; never over an existing file.

        plan only names the backup and creates nothing."""
        base = path.name + ".bak-" + self.stamp
        number = 1
        while True:
            backup = path.with_name(base if number == 1 else base + "-" + str(number))
            number += 1
            if self.dry:
                if not (backup.exists() or backup.is_symlink()):
                    return backup
                continue
            try:
                fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            with os.fdopen(fd, "wb") as handle, open(path, "rb") as source:
                shutil.copyfileobj(source, handle)
            shutil.copystat(path, backup)
            return backup

    def hooks(self, plugin):
        def change(data, path):
            def put(key, value):
                if key in data and not is_kit_key(data[key]):
                    self.say("replaced: " + str(path) + " key " + key + " (its command is not in the kit)")
                data[key] = value
            put("tenant-kit", kit_hooks_key())
            if plugin:
                put("openviking", ov_hooks_key())
            elif "openviking" in data and is_kit_key(data["openviking"]):
                del data["openviking"]
            return data
        self.edit_json(self.config / "hooks.json", change)

    def mcp(self, plugin, codemode=None):
        """One edit of mcp_config.json: mcpServers.openviking by the plugin, mcpServers.codemode by the profile of
        --mcp-codemode and by the record of the codemode entry (see Codemode); then the record. Without the plugin
        and --mcp-codemode (also for remove), it deletes the kit's own entries. True when mcpServers.codemode is the
        kit's entry after the edit."""
        found = self.read_value_record(self.codemode_record, "codemode", "the kit writes and deletes no mcpServers."
                                       + CODEMODE_SERVER + " and adds no " + CODEMODE_RULE + " rule; that rule goes "
                                       "when the allow-rules record " + str(self.record) + " holds it")
        record_ok = found is not False
        recorded, record_exists = found if record_ok else (None, False)
        result = {"codemode": False, "record": recorded}

        def change(data, path):
            servers = data.get("mcpServers")
            if plugin or (codemode and record_ok):
                if "mcpServers" not in data:
                    servers = data["mcpServers"] = {}
                elif not isinstance(servers, dict):
                    raise Skip("has mcpServers that is not a JSON object")
            if plugin:
                servers["openviking"] = {"command": "node", "args": [str(plugin / PROXY)]}
            elif isinstance(servers, dict) and is_kit_mcp(servers.get("openviking")):
                del servers["openviking"]
            if record_ok:
                self.codemode_change(servers if isinstance(servers, dict) else {}, path, codemode, recorded, result)
            return data
        if not self.edit_json(self.config / "mcp_config.json", change):
            return False
        if record_ok:
            self.write_value_record(self.codemode_record, "codemode", result["record"], recorded, record_exists)
        return result["codemode"]

    def codemode_change(self, servers, path, codemode, recorded, result):
        """Set or delete mcpServers.codemode in the servers object in place; see Codemode. The entry is the kit's
        only when it equals the entry of the record; result["record"] gets the kit's entry after the change."""
        present = CODEMODE_SERVER in servers
        owned = present and recorded is not None and same_json(servers[CODEMODE_SERVER], recorded)
        result["record"] = None
        if not codemode:
            if owned:
                del servers[CODEMODE_SERVER]
            return
        if present and not owned:
            self.say("skipped: " + str(path) + " key mcpServers." + CODEMODE_SERVER + " is not the entry of the record "
                     + str(self.codemode_record) + " (yours, a name clash); the kit leaves it and writes no codemode "
                     "entry and no " + CODEMODE_RULE + " rule")
            return
        value = codemode_entry(self.config / CODEMODE_LIST, codemode)
        if not (present and same_json(servers[CODEMODE_SERVER], value)):
            self.say("codemode: mcpServers." + CODEMODE_SERVER + " runs node " + " ".join(value["args"]))
        servers[CODEMODE_SERVER] = value
        result["codemode"] = True
        result["record"] = value

    def codemode_parts(self, profile):
        """The list file with the defaults when no file has its name, and one line for each missing part that the
        server needs (see Codemode)."""
        path = self.config / CODEMODE_LIST
        if path.is_symlink():
            self.say("skipped: " + str(path) + " is a link; the kit writes nothing through it")
        elif path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                data = None
            if is_version_1(data) and isinstance(data.get("servers"), list):
                self.say("codemode: keep the list file " + str(path) + " (servers: "
                         + ", ".join(str(name) for name in data["servers"]) + ")")
            else:
                self.say("warning: " + str(path) + " is not a list file of version 1; the kit keeps it, and the "
                         "codemode server does not start until you repair it")
        else:
            self.say("write: " + str(path) + " (the default list: servers " + ", ".join(CODEMODE_DEFAULTS["servers"])
                     + ")")
            if not self.dry:
                # O_EXCL: a list file that appears in the meantime is the user's and stays.
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    self.say("skipped: " + str(path) + " appeared during the run; the kit keeps it")
                else:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        json.dump(CODEMODE_DEFAULTS, handle, indent=2)
                        handle.write("\n")
        if not (profile / "mcp.json").is_file():
            self.say("warning: codemode: " + str(profile / "mcp.json") + " does not exist; a script reaches no server "
                     "until it does")
        missing = [name for name in CODEMODE_DEPENDENCIES
                   if not (CODEMODE_PACKAGE / "node_modules" / name / "package.json").is_file()]
        if missing:
            self.say(("codemode: " if self.dry else "warning: codemode: ") + str(CODEMODE_PACKAGE)
                     + " has no node_modules for " + ", ".join(missing) + "; the server needs npm ci --ignore-scripts "
                     "--omit=dev in that folder (install.sh runs it before the agy step)")

    def codemode_findings(self, codemode):
        """One `warning:` line for each entry of permissions.allow that lets agy run the tool codemode with no
        question, while the module is chosen or mcp_config.json has an entry codemode. Reads; writes nothing."""
        def read(path):
            try:
                data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
            except (OSError, ValueError, UnicodeDecodeError):
                return None
            return data if isinstance(data, dict) else None
        servers = (read(self.config / "mcp_config.json") or {}).get("mcpServers")
        if not codemode and not (isinstance(servers, dict) and CODEMODE_SERVER in servers):
            return
        settings = self.gemini / "antigravity-cli" / "settings.json"
        permissions = (read(settings) or {}).get("permissions")
        for rule in open_codemode_rules(permissions.get("allow") if isinstance(permissions, dict) else None):
            self.say("warning: " + str(settings) + " permissions.allow holds " + rule + ": agy runs each codemode "
                     "script with no question. Delete the rule, and answer the card of a codemode call with option 1 "
                     "or 2, never 3")

    def sandbox(self, skills):
        """The wanted sandbox rules (in order) and the full set that the kit owns; print one line per group."""
        groups, notes = sandbox_groups(self.home, self.gemini, os.environ)
        if not self.home.is_absolute():
            self.say("skipped: sandbox rules: the home folder " + repr(str(self.home)) + " is not absolute; the kit "
                     "writes no sandbox rule")
            return [], set(ALLOW)
        names = {skill.name for skill in skills}
        expected = {"herdr": HERDR_SKILL, "dummies": DUMMIES_SKILL, "memory-search": MEMORY_SEARCH_SKILL}
        wanted = []
        for skill in SANDBOX_SKILLS:
            if skill not in names:
                continue
            place = link_place(self.gemini, skill)
            own_place = skill not in expected or (skill_src(skills, skill) == expected[skill]
                                                  and kit_place(self.gemini, place, expected[skill]))
            if not own_place:
                self.say("skipped: sandbox rules for the link path " + str(place / "scripts") + ": the place is not "
                         "the kit's link; the rules of the kit path stay")
            for label, rules in groups[skill]:
                if not own_place:
                    rules = [(rule, path) for rule, path in rules if path != place / "scripts"]
                bad = sorted({str(path) for rule, path in rules if path is not None and unsafe(path)})
                good = [rule for rule, path in rules if path is None or not unsafe(path)]
                for path in bad:
                    self.say("skipped: sandbox rule for " + repr(path) + ": the path holds a bracket or a space; "
                             "the kit writes no rule with it")
                if len(good) > 3 and any(path is not None for rule, path in rules):
                    folders = list(dict.fromkeys(str(path) for rule, path in rules if path is not None
                                                 and not unsafe(path)))
                    scripts = list(dict.fromkeys(rule.rsplit("/", 1)[-1].rstrip(")") for rule in good))
                    self.say("sandbox: " + label + ": command(python3 <dir>/<script>) for " + ", ".join(scripts)
                             + " in " + " and ".join(folders))
                elif good:
                    self.say("sandbox: " + label + ": " + ", ".join(good))
                wanted.extend(rule for rule in good if rule not in wanted)
            if skill == "herdr":
                for note in notes:
                    self.say(note)
        if any(rule.startswith("command(") for rule in wanted):
            self.say("warning: the command(...) rules let the named Herdr scripts, page.py, state.py status, three "
                     "read-only okknow commands, the five allowed command prefixes of heliumpublic (tab, get, "
                     "snapshot, screenshot, open; tab also opens and closes a tab, open navigates, and screenshot "
                     "writes a local file), the memory-search command and the agent-mail check leave the agy "
                     "terminal sandbox with no question; they apply to a new agy session")
        if not wanted:
            self.say("sandbox: no herdr, dummies, okknow, heliumpublic, memory-search or agent-mail skill; no sandbox rules")
        return wanted, kit_rule_texts(groups)

    def read_record(self):
        """The rules of the record and whether the file exists; None when the record is a link, invalid JSON or of
        another shape (the kit then owns no rule and adds none)."""
        path = self.record
        if not (path.exists() or path.is_symlink()):
            return [], False
        data = None
        if path.is_symlink():
            refusal = "is a link"
        else:
            refusal = "is not a record of version 1 with a list of rules"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                refusal = "is not valid JSON"
        if (is_version_1(data) and isinstance(data.get("rules"), list)
                and all(isinstance(rule, str) for rule in data["rules"])):
            return list(dict.fromkeys(data["rules"])), True
        self.say("skipped: " + str(path) + " " + refusal + "; the kit owns no allow rule, adds none and deletes none")
        return None

    def read_value_record(self, path, key, refused):
        """The value of a record {"version": 1, <key>: <object or null>} (None: the kit owns none) and whether the
        file exists; False when the record is a link, invalid JSON or of another shape: one `skipped:` line that ends
        with the text refused, and the kit then touches no such value."""
        if not (path.exists() or path.is_symlink()):
            return None, False
        data = None
        if path.is_symlink():
            refusal = "is a link"
        else:
            refusal = "is not a record of version 1 with a " + key + " object or null"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                refusal = "is not valid JSON"
        if is_version_1(data) and key in data and (data[key] is None or isinstance(data[key], dict)):
            return data[key], True
        self.say("skipped: " + str(path) + " " + refusal + "; " + refused)
        return False

    def write_value_record(self, path, key, value, old, exists):
        """Write a value record after its JSON file; no write when it does not change, no new file for null."""
        if same_json(value, old) and (exists or value is None):
            return
        self.say("write: " + str(path))
        self.write_json(path, {"version": 1, key: value}, exists)

    def read_statusline_record(self):
        """The statusLine value of the record; see read_value_record."""
        return self.read_value_record(self.statusline_record, "statusLine", "the kit sets and deletes no statusLine")

    def write_statusline_record(self, value, old, exists):
        """Write the statusLine record after settings.json."""
        self.write_value_record(self.statusline_record, "statusLine", value, old, exists)

    def write_record(self, rules, old, exists):
        """Write the record after settings.json; no write when it does not change, no new file for no rule."""
        if rules == old and (exists or not rules):
            return
        self.say("write: " + str(self.record))
        self.write_json(self.record, {"version": 1, "rules": rules}, exists)

    def cli_settings(self, wanted, kit_texts, statusline):
        """One edit of antigravity-cli/settings.json: permissions.allow holds the wanted rules (in order) by the
        record (see Allow rules), and the statusLine key by statusline: "set" (apply) or "remove" (see Status line).
        An invalid record stops only its own part; a malformed settings.json stops the whole write."""
        found = self.read_record()
        record_ok = found is not None
        owned, exists = found if record_ok else ([], False)
        if not record_ok:
            wanted = []
        line_found = self.read_statusline_record()
        line_ok = line_found is not False
        recorded, line_exists = line_found if line_ok else (None, False)
        folder = self.gemini / "antigravity-cli"
        settings = folder / "settings.json"
        create = bool(wanted) or (statusline == "set" and line_ok)
        if not create and not (settings.exists() or settings.is_symlink()):
            # No file: no rule of the record and no statusLine of the record is in it.
            if record_ok:
                self.write_record([], owned, exists)
            if line_ok:
                self.write_statusline_record(None, recorded, line_exists)
            return
        if not self.safe_dir(folder, create=create):
            return
        result = {"record": [], "foreign": 0, "add": 0, "drop": 0, "statusLine": recorded}

        def change(data, path):
            # The containers of the kit are checked before any change, also with no wanted rule.
            permissions = data.get("permissions")
            if "permissions" in data and not isinstance(permissions, dict):
                raise Skip("has permissions that is not a JSON object")
            if isinstance(permissions, dict) and "allow" in permissions and not isinstance(permissions["allow"], list):
                raise Skip("has permissions.allow that is not a JSON list")
            if record_ok:
                self.allow_change(data, wanted, owned, kit_texts, result)
            if line_ok:
                self.statusline_change(data, path, statusline, recorded, result)
            return data
        if not self.edit_json(settings, change):
            return
        if result["add"] or result["drop"]:
            self.say("allow rules: add " + str(result["add"]) + " and record them, delete " + str(result["drop"])
                     + " of the record that are not wanted now")
        if result["foreign"]:
            self.say("allow rules: " + str(result["foreign"]) + " entries of permissions.allow equal a rule of the "
                     "kit and are not in the record " + str(self.record) + "; the kit leaves them (they are yours)")
        if record_ok:
            self.write_record(result["record"], owned, exists)
        if line_ok:
            self.write_statusline_record(result["statusLine"], recorded, line_exists)

    def allow_change(self, data, wanted, owned, kit_texts, result):
        """Change permissions.allow of the settings data in place; see Allow rules."""
        permissions = data.get("permissions")
        # cli_settings has checked the types of permissions and permissions.allow.
        if wanted:
            if "permissions" not in data:
                permissions = data["permissions"] = {}
            if "allow" not in permissions:
                permissions["allow"] = []
        elif not (isinstance(permissions, dict) and isinstance(permissions.get("allow"), list)):
            return
        # Only a string can be a rule of the kit; each other entry (an object, a list) stays in its place.
        allow = permissions["allow"]
        present = {rule for rule in allow if isinstance(rule, str)}
        drop = {rule for rule in owned if rule in present and rule not in wanted}
        add = [rule for rule in wanted if rule not in present]
        result["record"] = [rule for rule in owned if rule in present and rule in wanted] + add
        result["foreign"] = len({rule for rule in present if rule in kit_texts and rule not in owned})
        result["add"], result["drop"] = len(add), len(drop)
        permissions["allow"] = [rule for rule in allow if not (isinstance(rule, str) and rule in drop)] + add

    def statusline_change(self, data, path, statusline, recorded, result):
        """Set or remove the statusLine key of the kit in the settings data; see Status line. The key is the kit's
        only when it equals the value of the record; each other statusLine stays."""
        present = "statusLine" in data
        owned = present and recorded is not None and same_json(data["statusLine"], recorded)
        if statusline == "remove":
            if owned:
                self.say("statusline: remove the ops-footer status line of the kit")
                del data["statusLine"]
            elif present:
                self.say("skipped: " + str(path) + " key statusLine is not the one in the record " + str(
                    self.statusline_record) + "; the kit leaves it (yours)")
            result["statusLine"] = None
            return
        if present and not owned:
            self.say("skipped: " + str(path) + " key statusLine is not the one in the record " + str(
                self.statusline_record) + "; the kit leaves it (yours)")
            return
        value = statusline_value()
        if not (present and same_json(data["statusLine"], value)):
            self.say("statusline: " + value["command"])
            data["statusLine"] = value
        result["statusLine"] = value

    # Other actions ----------------------------------------------------------------------------------------------

    def herdr(self):
        if not shutil.which("herdr"):
            self.say("herdr: no herdr command on PATH; the Herdr integration for agy is not installed")
            return
        if self.gemini != self.home / ".gemini":
            self.say("herdr: --gemini is not ~/.gemini; run herdr integration install antigravity-cli yourself")
            return
        self.say("herdr: herdr integration install antigravity-cli")
        if self.dry:
            return
        try:
            done = subprocess.run(["herdr", "integration", "install", "antigravity-cli"], capture_output=True,
                                  text=True, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            self.say("warning: herdr integration install antigravity-cli failed: " + str(error))
            return
        lines = [line for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()]
        last = lines[-1] if lines else ""
        if done.returncode:
            self.say("warning: herdr integration install antigravity-cli failed (exit " + str(done.returncode) + "): " + last)
        else:
            self.say("herdr: " + last)

    def shell_warnings(self):
        for name in SHELL_FILES:
            path = self.home / name
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            if any(line.strip() == INSTALLER_MARK for line in lines):
                self.say("warning: " + str(path) + " holds the PATH line of the agy installer ('" + INSTALLER_MARK
                         + "'); it can put plain pi and claude before the kit shims. The kit changes no shell file.")

    def apply(self, skills, artifactr, walkr, codemode=None):
        if not self.config.is_dir():
            self.say("agy: " + str(self.config) + " is absent. Run agy one time and sign in, then run the installer again.")
            return
        off, note = kit_skills_off.read(self.home)
        if note:
            self.say(note)
        off = off["agy"]
        # The rule of memory-search names the skill, so it comes only when the skill place is the kit's (as sandbox()).
        memory_search = skill_src(skills, "memory-search")
        memory_rule = memory_search is not None and "memory-search" not in off
        place = link_place(self.gemini, "memory-search")
        if memory_rule and not (memory_search == MEMORY_SEARCH_SKILL
                                and kit_place(self.gemini, place, MEMORY_SEARCH_SKILL)):
            self.say("skipped: the rule " + MEMORY_SEARCH_RULE.name + ": the place " + str(place)
                     + " is not the kit's link")
            memory_rule = False
        # The rule of agent-mail names the skill too, so it follows the same rule.
        agent_mail = skill_src(skills, "agent-mail")
        mail_rule = agent_mail is not None and "agent-mail" not in off
        place = link_place(self.gemini, "agent-mail")
        if mail_rule and not (agent_mail == AGENT_MAIL_SKILL and kit_place(self.gemini, place, AGENT_MAIL_SKILL)):
            self.say("skipped: the rule " + AGENT_MAIL_RULE.name + ": the place " + str(place)
                     + " is not the kit's link")
            mail_rule = False
        self.rules(artifactr, memory_rule, mail_rule)
        self.skills(skills, walkr, off)
        skills = [skill for skill in skills if skill.name not in off]
        plugin, rejected = resolve_plugin(self.home)
        if not plugin:
            for folder, missing in rejected:
                self.say("warning: openviking: skipped incomplete plugin folder " + str(folder)
                         + " (missing " + ", ".join(missing) + ")")
            self.say("openviking: no complete OpenViking Claude Code plugin in marketplace metadata or "
                     + str(self.home / PLUGIN_CACHE) + "; no OpenViking hooks, MCP entry or allow rules")
        else:
            self.say("openviking: the hooks send the conversation of each agy session to your OpenViking server"
                     " (plugin " + str(plugin) + ")")
        config_ok = self.safe_dir(self.config, create=False)
        codemode_ok = False
        if config_ok:
            self.hooks(plugin)
            if codemode:
                self.codemode_parts(codemode)
            codemode_ok = self.mcp(plugin, codemode)
        wanted, kit_texts = self.sandbox(skills)
        if config_ok:
            if codemode_ok:
                self.say("codemode: the allow rule " + CODEMODE_RULE + "; the tool codemode gets no rule, so agy asks "
                         "for each codemode script")
            self.cli_settings((list(ALLOW) if plugin else []) + wanted + ([CODEMODE_RULE] if codemode_ok else []),
                              kit_texts | {CODEMODE_RULE}, "set")
            self.codemode_findings(codemode)
        self.herdr()
        self.shell_warnings()

    def remove(self):
        if not self.config.is_dir():
            self.say("agy: " + str(self.config) + " is absent; nothing to remove")
            return
        for sub in ("rules", "skills"):
            folder = self.config / sub
            if folder.is_dir() and self.safe_dir(folder, create=False):
                for entry in sorted(folder.iterdir()):
                    self.unlink_kit(entry, owned=self.is_own_walkr if sub == "skills" else is_kit_link)
        if not self.safe_dir(self.config, create=False):
            return

        folder = self.config / "skills"
        if not os.path.lexists(folder) or self.safe_dir(folder, create=False):
            for name in PLANNING_SKILLS:
                self.clear_orphan_record(folder / name)

        def hooks(data, path):
            for key in ("tenant-kit", "openviking"):
                if key in data and is_kit_key(data[key]):
                    del data[key]
            return data

        if (self.config / "hooks.json").exists() or (self.config / "hooks.json").is_symlink():
            self.edit_json(self.config / "hooks.json", hooks)
        # mcpServers.openviking of the kit shape and the codemode entry of the record; an absent file stays absent.
        self.mcp(None)
        groups, _ = sandbox_groups(self.home, self.gemini, os.environ)
        self.cli_settings([], kit_rule_texts(groups), "remove")
        if (self.config / CODEMODE_LIST).exists() or (self.config / CODEMODE_LIST).is_symlink():
            self.say("keep: " + str(self.config / CODEMODE_LIST) + " (the codemode list file is yours)")


def skill_src(skills, name):
    """The --skill folder with the name, or None."""
    return next((skill for skill in skills if skill.name == name), None)


def skill_folders(values):
    skills = []
    for value in values:
        path = Path(value).resolve()
        if not path.is_relative_to(KIT):
            raise Usage("--skill " + value + " is not a folder of the kit " + str(KIT))
        if not (path / "SKILL.md").is_file():
            raise Usage("--skill " + value + " has no SKILL.md")
        if any(skill.name == path.name for skill in skills):
            raise Usage("two --skill folders have the name " + path.name)
        skills.append(path)
    return skills


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kit_agy.py", description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("plan", "apply", "remove"))
    parser.add_argument("--skill", action="append", default=[], metavar="DIR")
    parser.add_argument("--artifactr", action="store_true")
    parser.add_argument("--walkr", action="store_true")
    parser.add_argument("--mcp-codemode", metavar="PROFILE")
    parser.add_argument("--gemini", metavar="DIR")
    args = parser.parse_args(argv)
    if args.action == "remove" and (args.skill or args.artifactr or args.walkr or args.mcp_codemode):
        parser.error("remove takes only --gemini")
    home = Path.home()
    gemini = Path(os.path.abspath(os.path.expanduser(args.gemini))) if args.gemini else home / ".gemini"
    # The profile folder of a new profile does not exist yet when install.sh prints its plan.
    codemode = Path(os.path.abspath(os.path.expanduser(args.mcp_codemode))) if args.mcp_codemode else None
    try:
        skills = skill_folders(args.skill)
        core_clash = [skill.name for skill in skills if skill.name in CORE_COMMAND_SKILLS]
        if core_clash:
            raise Usage("--skill " + core_clash[0] + " has the name of an agy command skill of the component; "
                        "apply links that name to " + str(PACKAGE / "skills" / core_clash[0]))
        clash = [skill.name for skill in skills if skill.name in WALKR_SKILLS] if args.walkr else []
        if clash:
            raise Usage("--skill " + clash[0] + " has the name of a Walkr skill; --walkr links that name to "
                        + str(walkr_copy(home, clash[0])))
        if skill_src(skills, "herdr") is not None:
            herdr_clash = [skill.name for skill in skills if skill.name in HERDR_COMMAND_SKILLS]
            if herdr_clash:
                raise Usage("--skill " + herdr_clash[0] + " has the name of an agy command skill of herdr; "
                            "--skill herdr links that name to " + str(PACKAGE / "skills" / herdr_clash[0]))
    except Usage as error:
        print("kit_agy.py: " + str(error), file=sys.stderr)
        return 2
    run = Run(gemini, home, dry=args.action == "plan")
    if args.action == "remove":
        run.remove()
    else:
        run.apply(skills, args.artifactr, args.walkr, codemode)
    return 0


if __name__ == "__main__":
    sys.exit(main())

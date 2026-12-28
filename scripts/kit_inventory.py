#!/usr/bin/env python3
"""Show the state of each kit resource in one Pi profile, and the plan of an install.sh run. Read-only.

Usage: kit_inventory.py --kit <root> --profile <dir> [--json | --plain] [--name <name>]
           [--with <modules>] [--shell bash|zsh|none] [--dummies] [--claude-plugin] [--runtime pi|<path>]

The script reads config/manifest.json, config/catalog.json, the files of the profile and the
state files of the user. It writes no file of the profile or of the home directory. The version
probe of scripts/check_runtime.py runs `pi`, `node` and `python3` once each with
`--version`; Pi gets an empty temporary agent directory that the probe makes and removes.
A refusal prints one line on standard error and exits 2. `--json` is the default output.
`--plain` prints a boxed table, with color only on a terminal and without `NO_COLOR`.

The JSON form, the contract of the installer TUI (scripts/kit_tui.py):

    {"profile": "<absolute profile directory>",
     "runtime": {"pi": R, "node": R, "python": R},
     "items": [{"name": "<catalog name>", "group": "<catalog group id>",
                "installed": true | false | "partial",
                "active": true | false | null,
                "version_installed": "<version>" | null,
                "version_pinned": "<version>" | null,
                "state_source": ["<absolute path>", ...],
                "plan": "install" | "upgrade" | "keep" | "remove" | "skip"}, ...]}

    R = {"installed": "<version>" | null, "required": "<pin or range>",
         "status": "match" | "untested_in_range" | "mismatch" | "missing" | "unparsed"}

- Each R is an object with exactly these three keys, for each of the three runtime keys.
- `items` has one entry for each item of config/catalog.json, in the order of the catalog. An item has
  exactly the eight keys above.
- `installed`: true when the item is registered and each of its parts is present where its reader finds it:
  the resource files that the manifest declares, as Pi discovers them or as the package of the entry offers
  them, and the command and Claude Code links of the item. A file that the filter of a package entry leaves
  out on purpose, for example a delta entry (`autoload: false`) that does not name it, is present: the item is
  installed and not active. "partial": some parts are present, for example a package entry without its files,
  a package folder with only package.json, or a link without the package entry. false: no part is present. A
  local package entry whose path does not exist counts as false; an npm entry without its files is "partial".
  A command link that points to another place (another clone) is present: install.sh keeps it.
- `active`: true when Pi loads at least one resource of the item for the selected runtime and each own
  switch of the item is on (a settings key, an environment override, a builtin switch, the off switches of
  the OpenViking and AgentCore extensions). Of two rows with the same real path, the one that Pi keeps
  decides. false when the item is present but off. DUMMIES is active only with its autostart block in the
  profile and the Pi switch on; the switch alone is false. null when the item is not installed and has no switch of
  its own, or when it has no on/off state (for example the shell block). For an unclear macOS extension
  filter, report false for the legacy migration and null for an existing replacement. An uncertain
  desktop package or extension path gives null, not a selection in the installer.
- `state_source` holds the files that the state comes from, when they exist, also a file that Pi loads from
  outside the package entry, for example a link in ~/.agents/skills. The record of another installer,
  for example ~/.config/tenant-pi/overlay.json, is outside this contract and is not read: Pi reads settings.json.
- A Claude Code skill link that the off record names (~/.local/share/tenant-pi/skills-off.json of the Configuratr
  page, scripts/kit_skills_off.py) is no missing part: the run does not link it, and the record is in
  `state_source`. `--plain` names each skill of the record in the plan box, for Claude Code and for agy.
- `plan` is the result of an install.sh run with the selection. The run repairs and updates parts and leaves
  each own switch as it is. install: the item is absent and the run adds it. upgrade: the run changes an
  installed item (a new pin, a moved or missing package entry, a missing part, a stale generated file). An
  item that is off can get upgrade: the run repairs it, and it stays off (`active: false`). keep: the
  item is installed, active (or has no on/off state) and the run leaves it as it is. skip: the run leaves the
  item absent or off; an installed item whose switch is off and that the run does not change is skip, not keep.
  remove: the run takes the item out: an AWS row (a component with a git
  source) that the kit installed and that the selection leaves out; claude-aws-plugins with --claude-aws and no
  AWS row. A removal takes out only the parts that the kit wrote (scripts/kit_aws.py).
- The TUI initializes each selection from `active` only: true is selected, false and null are not. It does not
  read `plan` for the selection, so an upgrade with `active: false` starts unselected.
- The selection: `--with` as in install.sh (a comma list, `all` or `none`), `--dummies`,
  `--claude-plugin`, `--claude-aws`, `--adopt-aws`, `--shell` and `--runtime`. Without `--with`, the selection is the optional modules
  that the profile has now. The core install (core, the Tenantext items, questions) is always in it.
  Without `--runtime`, the runtime is the choice of the launcher of the profile, else `pi`.
"""
import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
from contextlib import ExitStack  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
import platform  # noqa: E402
import posixpath  # noqa: E402
import re  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import textwrap  # noqa: E402
from urllib.parse import unquote  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import check_runtime, kit_aws, kit_commands, kit_skills_off, kit_tui, mcp_to_native  # noqa: E402
from scripts.validate import Invalid, load, manifest as checked_manifest, npm_parts, parse  # noqa: E402

PLANS = ("install", "upgrade", "keep", "remove", "skip")
# The --with names of install.sh. questions is in the core install; its old --with name stays valid.
# The marker files of the kit edition (the rule of packages/servr/server/edition.py and install.sh): Claude Code and
# agy are in an edition only when the herdr skill holds their marker. A folder test is no proof: a pull that removes
# the tracked files of packages/tenantext/claude-code or packages/agy keeps the folder when it holds an ignored file.
EDITION_MARKERS = {"claude": "packages/tenantext/skills/herdr/scripts/harness_claude.py",
                   "agy": "packages/tenantext/skills/herdr/scripts/harness_agy.py"}


def edition_has(kit, harness):
    """True when the clone at kit is of an edition with the harness (claude or agy)."""
    return (kit / EDITION_MARKERS[harness]).is_file()


# agy is in the full edition only: a clone without the agy marker (the core edition) has no agy module.
MODULES = tuple(one for one in ("wiki", "hermes", "mcp-codemode", "computer-use", "computer-use-macos", "okknow",
                                "servr", "heliumpublic", "walkr", "memory", "memory-search", "agent-mail", "commandr", "confluence",
                                "questions", "agy", "aws-core", "aws-agents", "aws-data-analytics",
                                "aws-agents-for-devsecops", "aws-startup-advisor", "aws-emulator")
                if one != "agy" or edition_has(ROOT, "agy"))
# Catalog items that one --with name selects.
MODULE_ITEMS = {"servr": ("servr", "artifactr", "servr-prompt"), "walkr": ("walkr", "walkr-prompts")}
# Catalog items that are not manifest components.
EXTRA_ITEMS = ("mcp-codemode", "memory", "claude-code-plugin", "claude-aws-plugins", "dummies", "shell-rc",
               "launcher")
# install.sh does not install these two; a run keeps them as they are.
MANUAL = ("openviking", "agentcore")
# The command link of a kit package whose command has another name than its id: the confluence wrapper keeps the name
# confluence free for the command of confluence-cli.
COMMAND_NAMES = {"confluence": "confluence-kit"}
PLUGIN = "computer-use-linux@computer-use-linux"
# The Walkr commands that install.sh links into ~/.local/bin, with their files in packages/walkr/src.
WALKR_LINKS = (("walkr", "cli.js"), ("walkr-compare", "walkr-compare.js"), ("walkr-feedback", "walkr-feedback.js"))
# The Herdr skill commands that install.sh links into ~/.local/bin, with their files in packages/tenantext.
HERDR_LINKS = (("herdr-role-set", "skills/herdr/scripts/role_set.py"), ("herdr-place", "skills/herdr/scripts/place.py"))
# The commands of the retired Walkr modes (packages/walkr/CHANGELOG.md). An earlier install linked them and wrote one
# skill for each; install.sh removes its own links, and the Walkr setup removes its own unchanged skills.
WALKR_RETIRED = (("walkr-core", "walkr-core.js"), ("walkr-double", "walkr-double.js"),
                 ("walkr-coinflip", "walkr-coinflip.js"), ("walkr-trainer", "walkr-trainer.js"))
# The memory viewer of servr, the local server, and the packages that install.sh imports to check its
# dependencies.
MEMORY_PACKAGE = "packages/memory"
MEMORY_DEPENDENCIES = ("@aws-sdk/client-bedrock-agentcore", "@aws-sdk/credential-provider-ini")
# The roots of the Walkr setup (installSkills of packages/walkr/src/setup.js with global: true).
WALKR_ROOTS = (".claude", ".codex", ".agents")


def edition_absent(kit):
    """The catalog items of the harnesses that this edition does not hold. The core edition has neither marker
    (scripts/editions/core.txt). The inventory and the screen of install.sh leave these items out."""
    return {*(() if edition_has(kit, "agy") else ("agy",)),
            *(() if edition_has(kit, "claude") else ("claude-code-plugin", "claude-aws-plugins"))}


def edition_off(kit, off):
    """The result of kit_skills_off.read without the harnesses that this edition does not hold."""
    names, note = off
    held = {harness: edition_has(kit, harness) for harness in EDITION_MARKERS}
    return {harness: found for harness, found in names.items() if held.get(harness, True)}, note
# The placeholders that the Walkr setup replaces in a skill file, in its order: (placeholder, file in src).
WALKR_COMMANDS = (("{{LOCAL_COMPARE_COMMAND}}", "walkr-compare.js"), ("{{LOCAL_FEEDBACK_COMMAND}}", "walkr-feedback.js"))
# The instruction files that Pi loads from the profile, in the order of the DUMMIES state script.
PI_CONTEXT_FILES = ("AGENTS.override.md", "AGENTS.md", "AGENTS.MD", "CLAUDE.md", "CLAUDE.MD")
DUMMIES_BEGIN, DUMMIES_END = "<!-- dummies-autostart:begin -->", "<!-- dummies-autostart:end -->"
# Tenantext items with an on/off setting of their own: (file in the profile, key, value that means off,
# environment variable that overrides the key). The extensions read the files from their agent directory,
# which is the profile.
OWN_SWITCHES = {"context-meter": ("context-meter/settings.json", "enabled", False, None),
                "ops-footer": ("ops-footer/settings.json", "enabled", False, None),
                "next-prompt": ("next-prompt/settings.json", "enabled", False, None),
                "copilot-usage": ("copilot-usage/settings.json", "mode", "off", "TENANTEXT_COPILOT_USAGE"),
                "google-ultra-usage": ("google-ultra-usage/settings.json", "enabled", False, None),
                "anthropic-usage": ("anthropic-usage/settings.json", "mode", "off", "TENANTEXT_ANTHROPIC_USAGE")}
MODES = ("auto", "on", "off")
NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
PI_TYPES = ("extensions", "skills", "prompts")
BUILTIN = "builtin:"
BUILTINS = ("mcp", "llama.cpp", "codemode", "tool-search")
OTHER_NON_LOCAL = re.compile(r"(git:|github:|https?:|ssh:|builtin:)")
# The precedence of a resource row in the user scope, as resourcePrecedenceRank of Pi: lower wins.
RANK = {"local": 2, "auto": 3, "package": 4}
# The tools that Pi turns on when defaultTools does not change them (DEFAULT_TOOL_NAMES of Pi).
DEFAULT_TOOLS = ("read", "bash", "edit", "write")
# The bool words of the OpenViking settings (TRUE_WORDS and FALSE_WORDS of shared/config-schema.mjs).
OV_TRUE, OV_FALSE = ("1", "true", "yes", "on"), ("0", "false", "no", "off")
# The bound of the loop of ov_bool that unwraps nested one-item arrays; json.loads stops before 1000 levels.
OV_ARRAY_DEPTH = 10000
# The characters that String.prototype.trim of JavaScript removes (WhiteSpace and LineTerminator).
JS_SPACE = "".join(map(chr, (9, 10, 11, 12, 13, 32, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F,
                             0x205F, 0x3000, 0xFEFF)))
# The patterns of validateConfig and validateId of packages/agentcore-memory-core (src/index.mjs, src/ids.mjs).
AC_FIELDS = {"schemaVersion", "memoryId", "region", "profile", "actorId", "projects", "topK", "recallTimeoutMs",
             "writeTimeoutMs", "ledgerPath", "hostLabel"}
AC_MEMBERSHIP_FIELDS = {"projectId", "role", "remotes", "directories"}
AC_ROLES = ("member", "maintainer")
AC_REGION = re.compile(r"[a-z]{2}(?:-[a-z]+)+-[0-9]+")
AC_MEMORY_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,127}")
AC_LABEL = re.compile(r"[A-Za-z0-9._-]{1,64}")
AC_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LAUNCHER_RUNTIME = "# tenant-pi runtime: "


class Refusal(Exception):
    """One line for standard error; the script exits 2."""


def read_json(path, strict=False):
    """The JSON value of a file, or None when it is absent. A strict read refuses a file that is not valid."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        if strict:
            raise Refusal(f"{path} is not readable JSON ({type(error).__name__})") from None
        return None


def read_text(path):
    """The text of a file without newline changes, or None."""
    try:
        return Path(path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def has_lines(path, *wanted):
    """True when the text file holds each wanted line. Only the marker lines are compared; no text is kept."""
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as stream:
            found = {line.rstrip("\r\n").rstrip(" \t") for line in stream} & set(wanted)
    except OSError:
        return False
    return found == set(wanted)


def version_of(package_dir):
    data = read_json(Path(package_dir) / "package.json")
    return data.get("version") if isinstance(data, dict) and isinstance(data.get("version"), str) else None


def resolves_to(link, target):
    return link.is_symlink() and link.exists() and link.resolve() == Path(target).resolve()


def strings(value):
    return [one for one in value if isinstance(one, str)] if isinstance(value, list) else None


def parts(count, total):
    return True if total and count == total else "partial" if count else False


# ---------------------------------------------------------------------------
# Pi resource discovery: a port of packages/tenantext/extensions/resources/inventory.ts (patterns, file
# discovery, package sources and inventoryFromParsed). docs/resources.md, "How Pi reads a list", has the rules.
# ---------------------------------------------------------------------------

def posix(path):
    return str(path).replace(os.sep, "/")


def glob_regex(glob):
    """A subset of minimatch: `*`, `**`, `?`, `[...]`, `{a,b}`. `*` and `?` do not match a leading dot."""
    out, braces, i = "", 0, 0
    while i < len(glob):
        c = glob[i]
        start = i == 0 or glob[i - 1] == "/"
        if c == "*":
            if glob[i + 1:i + 2] == "*" and start and (glob[i + 2:i + 3] == "/" or i + 2 == len(glob)):
                if glob[i + 2:i + 3] == "/":
                    out, i = out + r"(?:(?!\.)[^/]+/)*", i + 2
                else:
                    out, i = out + r"(?:(?!\.)[^/]+(?:/|$))*", i + 1
            else:
                while glob[i + 1:i + 2] == "*":
                    i += 1
                out += (r"(?!\.)" if start else "") + "[^/]*"
        elif c == "?":
            out += (r"(?!\.)" if start else "") + "[^/]"
        elif c == "[":
            end = glob.find("]", i + 2)
            if end < 0:
                out += r"\["
            else:
                body = glob[i + 1:end].replace("\\", "\\\\")
                out, i = out + "[" + ("^" + body[1:] if body.startswith("!") else body) + "]", end
        elif c == "{" and glob.find("}", i) > i:
            out, braces = out + "(?:", braces + 1
        elif c == "}" and braces:
            out, braces = out + ")", braces - 1
        elif c == "," and braces:
            out += "|"
        else:
            out += re.escape(c)
        i += 1
    try:
        return re.compile("^" + out + "$")
    except re.error:
        return re.compile(r"(?!)")


def targets(path, base):
    """The relative path, the name and the full path; a SKILL.md also matches through its directory."""
    if path.startswith(BUILTIN):
        return {"rel": path, "name": path, "full": path}
    full, base = posix(path), posix(base)
    found = {"rel": posixpath.relpath(full, base), "name": posixpath.basename(full), "full": full}
    if found["name"] == "SKILL.md":
        parent = posixpath.dirname(full)
        found.update(parent_rel=posixpath.relpath(parent, base), parent_name=posixpath.basename(parent),
                     parent_full=parent)
    return found


def matches_pattern(path, patterns, base):
    values = targets(path, base).values()
    return any(glob_regex(posix(pattern)).match(value) for pattern in patterns for value in values)


def matches_exact(path, patterns, base):
    found = targets(path, base)
    exact = {found["rel"], found["full"], found.get("parent_rel"), found.get("parent_full")} - {None}
    return any(posix(pattern[2:] if pattern.startswith(("./", ".\\")) else pattern) in exact for pattern in patterns)


def is_override(entry):
    return entry[:1] in ("!", "+", "-")


def is_pattern(entry):
    return is_override(entry) or "*" in entry or "?" in entry


def overrides_enable(path, entries, base):
    """A discovered file or a builtin: on unless `!glob` matches; `+path` wins over `!`; `-path` over both."""
    pick = lambda prefix: [entry[1:] for entry in entries if entry.startswith(prefix)]  # noqa: E731
    enabled = not matches_pattern(path, pick("!"), base)
    if matches_exact(path, pick("+"), base):
        enabled = True
    return enabled and not matches_exact(path, pick("-"), base)


def apply_patterns(paths, patterns, base):
    """Filter lists: plain entries include (none means all), then `!` excludes, `+` adds back, `-` removes."""
    pick = lambda prefix: [pattern[1:] for pattern in patterns if pattern.startswith(prefix)]  # noqa: E731
    includes = [pattern for pattern in patterns if not is_override(pattern)]
    result = [path for path in paths if matches_pattern(path, includes, base)] if includes else list(paths)
    excludes = pick("!")
    result = [path for path in result if not matches_pattern(path, excludes, base)]
    forced = pick("+")
    for path in paths:
        if path not in result and matches_exact(path, forced, base):
            result.append(path)
    removed = pick("-")
    return [path for path in result if not matches_exact(path, removed, base)]


def apply_delta(paths, patterns, base):
    """The last entry that matches wins. For a package entry with `autoload: false`."""
    result = {}
    for pattern in patterns:
        target = pattern[1:] if is_override(pattern) else pattern
        exact = pattern[:1] in ("+", "-")
        for path in paths:
            if matches_exact(path, [target], base) if exact else matches_pattern(path, [target], base):
                result[path] = pattern[:1] not in ("-", "!")
    return result


def listing(directory):
    """(name, full path, is a directory, is a file) of each entry, by name; a broken link is left out."""
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    out = []
    for name in names:
        full = os.path.join(directory, name)
        try:
            mode = os.stat(full).st_mode
        except OSError:
            continue
        out.append((name, full, stat.S_ISDIR(mode), stat.S_ISREG(mode)))
    return out


def visible(name):
    return not name.startswith(".") and name != "node_modules"


def pi_manifest(root):
    """The resource fields of the `pi` field of package.json: {type: entries}, or None without one (readPiManifest of Pi)."""
    data = read_json(os.path.join(root, "package.json"))
    found = data.get("pi") if isinstance(data, dict) else None
    if not isinstance(found, dict):
        return None
    fields = {kind: entries for kind in (*PI_TYPES, "themes")
              if isinstance(entries := found.get(kind), list) and all(isinstance(one, str) for one in entries)}
    return fields or None


def extension_entries(directory):
    declared = [path for path in (os.path.normpath(os.path.join(directory, entry))
                                  for entry in (pi_manifest(directory) or {}).get("extensions", [])) if os.path.exists(path)]
    if declared:
        return declared
    for name in ("index.ts", "index.js"):
        if os.path.exists(os.path.join(directory, name)):
            return [os.path.join(directory, name)]
    return None


def auto_extensions(directory):
    if not os.path.exists(directory):
        return []
    root = extension_entries(directory)
    if root:
        return root
    out = []
    for name, full, is_dir, is_file in listing(directory):
        if not visible(name):
            continue
        if is_file and name.endswith((".ts", ".js")):
            out.append(full)
        elif is_dir:
            out += extension_entries(full) or []
    return out


def skill_entries(directory, mode, root=None):
    """Mode `pi`: Markdown files directly in the root count. Mode `agents`: Markdown files below the root count."""
    root = directory if root is None else root
    entries = listing(directory)
    for name, full, _, is_file in entries:
        if name == "SKILL.md" and is_file:
            return [full]
    out = []
    for name, full, is_dir, is_file in entries:
        if not visible(name):
            continue
        if is_file and name.endswith(".md") and ((directory == root) if mode == "pi" else (directory != root)):
            out.append(full)
        elif is_dir:
            out += skill_entries(full, mode, root)
    return out


def markdown_files(directory, recursive):
    out = []
    for name, full, is_dir, is_file in listing(directory):
        if not visible(name):
            continue
        if is_file and name.endswith(".md"):
            out.append(full)
        elif is_dir and recursive:
            out += markdown_files(full, True)
    return out


def resource_files_in(directory, kind):
    if kind == "skills":
        return skill_entries(directory, "pi")
    if kind == "extensions":
        return auto_extensions(directory)
    return markdown_files(directory, True)


def files_from_paths(paths, kind):
    out = []
    for path in paths:
        try:
            mode = os.stat(path).st_mode
        except OSError:
            continue
        if stat.S_ISREG(mode):
            out.append(path)
        elif stat.S_ISDIR(mode):
            out += resource_files_in(path, kind)
    return out


def expand_glob(pattern, root):
    """The entries below `root` that a manifest glob matches. Hidden path segments do not match."""
    regex = glob_regex(posix(pattern[2:] if pattern.startswith("./") else pattern))
    out = []

    def walk(directory):
        for name, full, is_dir, _ in listing(directory):
            if not visible(name):
                continue
            if regex.match(posix(os.path.relpath(full, root))):
                out.append(full)
            if is_dir:
                walk(full)
    walk(root)
    return sorted(out)


def manifest_entry_files(root, entries, kind):
    """The files that the entries of one manifest field name, after the own patterns of the field."""
    sources = [entry for entry in entries if not is_override(entry)]
    found = files_from_paths([one for entry in sources for one in (
        expand_glob(entry, root) if re.search(r"[*?]", entry) else [os.path.normpath(os.path.join(root, entry))])], kind)
    own = [entry for entry in entries if is_override(entry)]
    return apply_patterns(found, own, root) if own else found


def convention_files(root, kind):
    directory = os.path.join(root, kind)
    return resource_files_in(directory, kind) if os.path.exists(directory) else []


def manifest_files(root, kind):
    """collectManifestFiles of Pi, for a filter of a package entry: a manifest field with entries, else the
    conventional directory. An empty field falls back to the directory."""
    entries = (pi_manifest(root) or {}).get(kind)
    return manifest_entry_files(root, entries, kind) if entries else convention_files(root, kind)


def default_files(root, kind):
    """collectDefaultResources of Pi, without a filter for the type: a manifest field, also an empty one, else the
    conventional directory. An empty field offers nothing."""
    entries = (pi_manifest(root) or {}).get(kind)
    return manifest_entry_files(root, entries, kind) if entries is not None else convention_files(root, kind)


def resolve_from(text, base, home):
    path = text.strip(JS_SPACE)
    if path.startswith("file://"):
        path = unquote(path[len("file://"):])
    if path == "~":
        path = str(home)
    elif path.startswith("~/"):
        path = os.path.join(str(home), path[2:])
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(str(base), path))


def source_of(entry):
    source = entry if isinstance(entry, str) else entry.get("source") if isinstance(entry, dict) else None
    return source if isinstance(source, str) else None


def pi_npm_parts(source):
    """Pi's parseSource and parseNpmSpec for settings, not the manifest's exact pins."""
    if source is None or not source.startswith("npm:"):
        return None, None
    spec = source[4:].strip(JS_SPACE)
    # [^@] already includes slash. JS dot excludes all four line terminators. Versions can contain @.
    found = re.fullmatch(r"(@?[^@]+)(?:@([^\r\n\u2028\u2029]+))?", spec)
    return found.groups() if found else (spec, None)


def package_place(source, base, home):
    """(root, identity) of a package source below the agent directory, as packageRoot of inventory.ts, or None."""
    name, _ = pi_npm_parts(source)
    if name is not None:
        return os.path.join(str(base), "npm", "node_modules", name), "npm:" + name
    trimmed = source.strip(JS_SPACE)
    if not OTHER_NON_LOCAL.match(trimmed):
        root = resolve_from(trimmed, base, home)
        return root, "local:" + root
    url = re.sub(r"^git:", "", trimmed).strip()
    if url.startswith("github:"):
        url = "github.com/" + url[len("github:"):]
    url = re.sub(r"#.*$", "", re.sub(r"^[^@/]+@", "", re.sub(r"^[a-z+]+://", "", url, flags=re.I)))
    found = re.match(r"^([^/:]+)(?::\d+)?[/:](.+?)(?:\.git)?(?:@[^/]*)?/?$", url)
    if not found:
        return None
    path = re.sub(r"\.git$", "", found.group(2))
    return os.path.join(str(base), "git", found.group(1), path), f"git:{found.group(1)}/{path}"


class PiView:
    """The extensions, skills and prompts that Pi finds in the user scope of one profile, and their state.

    A port of inventoryFromParsed of packages/tenantext/extensions/resources/inventory.ts, steps 1 to 4.
    It differs in these points:
    - Only the user scope. A profile has no project directory, so `<cwd>/.pi` of a session is not read.
    - These rules follow dist/core/package-manager.js of Pi 1.5.2, where inventory.ts differs: a package
      directory without resources loads as one extension only for a local entry (resolveLocalExtensionSource),
      not for npm and git. Without a filter for a type, a manifest field that is an empty list offers nothing of
      that type (collectDefaultResources). With a filter for the type, an empty field falls back to the
      conventional directory (collectManifestFiles). Last, the rows get the precedence of Pi (toResolvedPaths):
      a settings entry, then a conventional directory, then a package. Of the rows with the same real path, Pi
      keeps only the first; a disabled link in extensions/ thus hides the enabled package file that it names.
      A comparison with the resolver of the installed Pi gave the same rows.
    """

    def __init__(self, profile, home, settings, packages):
        self.rows, seen, done = [], set(), set()

        def add(kind, path, enabled, source):
            # Pi keeps the first entry of each path (addResource).
            if (kind, path) in seen:
                return
            seen.add((kind, path))
            real = path
            if os.path.isdir(path):
                # A package directory that loads as one extension: Pi starts its index file.
                real = next((os.path.join(path, name) for name in ("index.ts", "index.js")
                             if os.path.exists(os.path.join(path, name))), path)
            real = os.path.realpath(real)
            self.rows.append({"kind": kind, "path": path, "posix": posix(path), "real": real, "real_posix": posix(real),
                              "key": os.path.realpath(path), "enabled": enabled, "source": source})

        # 1. Packages. Pi keeps the first entry of each package identity.
        for entry in packages:
            source = source_of(entry)
            place = package_place(source, profile, home) if source is not None else None
            if not place or place[1] in done:
                continue
            done.add(place[1])
            root = place[0]
            try:
                mode = os.stat(root).st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode):
                add("extensions", root, True, "package")
                continue
            filters = entry if isinstance(entry, dict) else None
            manifest = pi_manifest(root)
            for kind in PI_TYPES:
                patterns = strings(filters.get(kind)) if filters is not None and isinstance(filters.get(kind), list) else None
                if filters is None:
                    # No filter object: a manifest that leaves out a type offers nothing of that type.
                    files = [] if manifest is not None and kind not in manifest else default_files(root, kind)
                    enabled = set(files)
                elif filters.get("autoload") is False:
                    # A delta entry: only the files that its patterns name, the last match wins.
                    for path, on in (apply_delta(manifest_files(root, kind), patterns, root) if patterns else {}).items():
                        add(kind, path, on, "package")
                    continue
                elif patterns is not None:
                    # A filter list: an empty list turns each file of the type off.
                    files = manifest_files(root, kind)
                    enabled = set(apply_patterns(files, patterns, root)) if patterns else set()
                else:
                    files = default_files(root, kind)
                    enabled = set(files)
                for path in files:
                    add(kind, path, path in enabled, "package")
            # A local directory with no filter, no manifest field and no resource directory loads as one extension.
            if (filters is None and manifest is None and place[1].startswith("local:")
                    and not any(os.path.exists(os.path.join(root, kind)) for kind in (*PI_TYPES, "themes"))):
                add("extensions", root, True, "package")
        # 2. The explicit entries of the resource arrays of settings.json.
        for kind in PI_TYPES:
            entries = strings(settings.get(kind)) or []
            files = files_from_paths([resolve_from(entry, profile, home) for entry in entries if not is_pattern(entry)], kind)
            enabled = set(apply_patterns(files, [entry for entry in entries if is_pattern(entry)], profile))
            for path in files:
                add(kind, path, path in enabled, "local")
        # 3. The conventional directories. ~/.agents/skills belongs to the user scope with its own base.
        for kind, paths, base in (
                ("extensions", auto_extensions(os.path.join(profile, "extensions")), profile),
                ("skills", skill_entries(os.path.join(profile, "skills"), "pi"), profile),
                ("skills", skill_entries(os.path.join(home, ".agents", "skills"), "agents"), os.path.join(home, ".agents")),
                ("prompts", markdown_files(os.path.join(profile, "prompts"), False), profile)):
            overrides = strings(settings.get(kind)) or []
            for path in paths:
                add(kind, path, overrides_enable(path, overrides, base), "auto")
        # The precedence of Pi, then one row for each real path of a type: the stable sort keeps the order of the
        # rows of one rank, as Array.prototype.sort does.
        ranked, keys = sorted(self.rows, key=lambda row: RANK[row["source"]]), set()
        self.rows = []
        for row in ranked:
            if (row["kind"], row["key"]) not in keys:
                keys.add((row["kind"], row["key"]))
                self.rows.append(row)
        # 4. The builtin extensions of Pi.
        extensions = strings(settings.get("extensions")) or []
        self.builtins = {name: overrides_enable(BUILTIN + name, extensions, profile) for name in BUILTINS}

    def find(self, kind, files=(), suffixes=()):
        """The rows of one type whose file is one of `files` (by real path) or ends with one of `suffixes`."""
        wanted = {os.path.realpath(path) for path in files}
        return [row for row in self.rows if row["kind"] == kind and (
            row["real"] in wanted or any(row["posix"].endswith(one) or row["real_posix"].endswith(one) for one in suffixes))]


def resource_files(component):
    """(kind, path in the package) of each Pi resource that the manifest declares; a skill gives its SKILL.md."""
    for kind in PI_TYPES:
        for item in component["resources"].get(kind, []):
            yield kind, (item if kind != "skills" or item.endswith("SKILL.md") else item.rstrip("/") + "/SKILL.md")


# ---------------------------------------------------------------------------
# State.
# ---------------------------------------------------------------------------

class Inventory:
    def __init__(self, kit, profile, home, name, env, adopt=False):
        self.kit, self.profile, self.home, self.name, self.env, self.adopt = kit, profile, home, name, env, adopt
        try:
            self.manifest = load(kit / "config/manifest.json")
            checked_manifest(self.manifest)
        except Invalid as error:
            raise Refusal(f"config/manifest.json: {error}") from None
        self.components = self.manifest["components"]
        catalog = read_json(kit / "config/catalog.json", strict=True)
        if not isinstance(catalog, dict) or not isinstance(catalog.get("items"), list):
            raise Refusal("config/catalog.json has no items list")
        self.catalog = catalog
        names = [item.get("name") for item in catalog["items"] if isinstance(item, dict)]
        unknown = [one for one in names if one not in self.components and one not in EXTRA_ITEMS]
        missing = [one for one in [*self.components, *EXTRA_ITEMS] if one not in names]
        if unknown or missing or len(names) != len(set(names)) or len(names) != len(catalog["items"]):
            raise Refusal("config/catalog.json does not match the manifest: "
                          + ", ".join([*("unknown " + one for one in unknown), *("missing " + one for one in missing)]
                                      or ["a repeated or malformed item"]))
        self.settings_path = profile / "settings.json"
        settings = read_json(self.settings_path, strict=True)
        if settings is not None and not isinstance(settings, dict):
            raise Refusal(f"{self.settings_path} is not a JSON object")
        self.settings = settings or {}
        packages = self.settings.get("packages", [])
        if not isinstance(packages, list):
            raise Refusal(f"{self.settings_path}: packages must be a list")
        self.shared = packages
        self.claude = home / ".claude"
        # The core edition has no Claude Code step: no skill link, no desktop plugin, no Walkr skill in ~/.claude.
        self.claude_edition = edition_has(self.kit, "claude")
        self.walkr_roots = WALKR_ROOTS if self.claude_edition else tuple(one for one in WALKR_ROOTS if one != ".claude")
        # The skills that the Configuratr page turned off (scripts/kit_skills_off.py); a bad record turns nothing off.
        self.off, self.off_note = kit_skills_off.read(home)

    def resolve(self):
        """Read the resources that Pi finds with the package list of the profile."""
        self.packages = list(self.shared)
        self.registered = self.packages
        self.pi = PiView(str(self.profile), str(self.home), self.settings, self.packages)

    # --- package entries -------------------------------------------------------

    def tree_entry(self, rel):
        """(entry, root, here) of the first package entry of the kit package `rel`; here is False for another clone."""
        target = (self.kit / rel).resolve()
        tail = "/" + rel
        for entry in self.registered:
            source = source_of(entry)
            if source is None or source.startswith("npm:") or OTHER_NON_LOCAL.match(source.strip(JS_SPACE)):
                continue
            root = Path(resolve_from(source, self.profile, self.home))
            resolved = root.resolve()
            here = resolved == target or resolved.is_relative_to(target)
            if here or source.rstrip("/").endswith(tail) or tail + "/" in source:
                return entry, root, here
        return None, None, False

    # --- other state -----------------------------------------------------------

    def config_dir(self):
        base = self.env.get("XDG_CONFIG_HOME") or ""
        return Path(base) if os.path.isabs(base) else self.home / ".config"

    def claude_links(self, skills):
        """{state: [link paths]} of the Claude Code skill links of install.sh: linked, missing (the run links it), off
        (the off record names it, so the run leaves its place), other."""
        found = {"linked": [], "missing": [], "off": [], "other": []}
        if not self.claude_edition or not self.claude.is_dir():
            return found
        for skill in skills:
            if not (skill / "SKILL.md").is_file():
                continue
            dest = self.claude / "skills" / skill.name
            if resolves_to(dest, skill):
                found["linked"].append(dest)
            elif skill.name in self.off["claude"]:
                found["off"].append(dest)
            elif not dest.exists() and not dest.is_symlink():
                found["missing"].append(dest)
            elif dest.is_symlink() and (not dest.is_dir() or dest.resolve().is_relative_to(self.kit.resolve())):
                found["missing"].append(dest)
            else:
                found["other"].append(dest)
        return found

    def off_source(self, links):
        """[the off record] when it names a skill of `links` (claude_links), else []."""
        return [kit_skills_off.path(self.home)] if links["off"] else []

    def launcher(self):
        """(path, marked, runtime path or None, text) of the launcher ~/.local/bin/<name>."""
        path = self.home / ".local/bin" / self.name
        try:
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
        except (OSError, UnicodeDecodeError):
            text = ""
        lines = text.splitlines()
        marked = "# tenant-pi launcher: " + self.name in lines
        runtime = None
        if marked:
            try:
                runtime = check_runtime.launcher_runtime(path)
            except Invalid:
                runtime = None
        return path, marked, runtime, text

    def switch_on(self, cid, sources):
        """False when an own setting of the item turns it off. The environment variable wins, as in the extension.

        The extension reads the variable from the environment of Pi; this script reads its own environment, which a
        launcher started from the same shell passes on. A file that the extension rejects for another key gives its
        defaults in Pi (on); this script reads only the one key.
        """
        found = OWN_SWITCHES.get(cid)
        if found is None:
            return True
        rel, key, off, variable = found
        path = self.profile / rel
        data = read_json(path)
        value = data.get(key) if isinstance(data, dict) else None
        if isinstance(data, dict):
            sources.append(path)
        if variable and self.env.get(variable) in MODES:
            value = self.env.get(variable)
        return value != off


def state(installed, active=None, version_installed=None, version_pinned=None, sources=(), change=False, installs=True):
    """The facts of one item. change: the run changes the installed item. installs: the run of a selected, absent
    item makes it present and on; false when the run leaves it absent (mcp-codemode)."""
    return {"installed": installed, "active": active, "version_installed": version_installed,
            "version_pinned": version_pinned, "state_source": [str(path) for path in dict.fromkeys(sources)],
            "change": change, "installs": installs}


def tree_part(inv, component):
    """The Pi part of a kit tree package: its entry, which resources Pi finds, and the state that follows."""
    rel = component["source"]["path"]
    entry, root, here = inv.tree_entry(rel)
    files = list(resource_files(component))
    rows = {}
    for kind, file in files:
        candidates = [inv.kit / rel / file] + ([root / file] if root is not None and root.is_dir() else [])
        rows[file] = inv.pi.find(kind, candidates, ["/" + rel + "/" + file])
    found = [row for one in rows.values() for row in one]
    sources = [inv.settings_path] if entry is not None or found else []
    # A file that Pi loads from outside the package entry, for example a link in ~/.agents/skills, decides too.
    sources += [Path(row["path"]) for row in found if row["enabled"] and row["source"] != "package"]
    if entry is None and found:
        # Only explicit entries of the resource arrays: here when each of them is in this clone.
        kit = os.path.realpath(inv.kit / rel)
        here = all(row["real"].startswith(kit + os.sep) for row in found)
    if entry is None and not found:
        installed, active = False, None
    elif entry is not None and not root.exists() and not found:
        # A local package entry whose path does not exist: nothing of the package is installed.
        installed, active = False, None
    else:
        # A required file counts when Pi finds it, or when the package of the entry offers it and the filter of the
        # entry leaves it out, for example a delta entry (autoload false) that does not name it. A registration
        # whose package does not offer the file (no manifest field, no conventional directory) is partial.
        offered = set()
        if entry is not None and root.is_dir():
            for kind in {kind for kind, _ in files}:
                offered |= {os.path.realpath(path) for path in manifest_files(str(root), kind)}
        present = sum(1 for _, file in files if rows[file] or offered and os.path.realpath(root / file) in offered)
        installed = parts(present, len(files)) or "partial"
        active = any(row["enabled"] for row in found)
    folder = root if root is not None and root.is_dir() else root.parent if root is not None and root.is_file() else None
    version = version_of(folder) if folder is not None else version_of(inv.kit / rel) if found and here else None
    return {"installed": installed, "active": active, "version": version, "entry": entry, "root": root, "here": here,
            "sources": sources}


def tenantext_state(inv, cid, component):
    part = tree_part(inv, component)
    entry = part["entry"]
    pinned = version_of(inv.kit / "packages/tenantext")
    links = inv.claude_links([inv.kit / "packages/tenantext" / item for item in component["resources"]["skills"]])
    sources = list(part["sources"]) + links["linked"] + inv.off_source(links)
    cli_ok = cli_missing = False
    if cid == "herdr":
        for cmd_name, cmd_rel in HERDR_LINKS:
            cmd_link = inv.home / ".local/bin" / cmd_name
            cmd_ok = resolves_to(cmd_link, inv.kit / "packages/tenantext" / cmd_rel)
            cmd_in_kit = False
            if cmd_link.is_symlink():
                try:
                    cmd_in_kit = cmd_link.resolve().is_relative_to(inv.kit.resolve())
                except (OSError, RuntimeError):
                    cmd_in_kit = False
            # As herdr_link_state of install.sh: keep a command or foreign link (also dangling).
            cmd_kept = (cmd_link.exists() or cmd_link.is_symlink()) and not cmd_ok and not cmd_in_kit
            if cmd_link.exists() or cmd_link.is_symlink():
                sources.append(cmd_link)
            cli_ok = cli_ok or cmd_ok
            cli_missing = cli_missing or not (cmd_ok or cmd_kept)
    if part["installed"] is False:
        return state("partial" if (links["linked"] or cli_ok) else False, None, None, pinned, sources, change=True)
    on = inv.switch_on(cid, sources)
    active = part["active"] and on
    installed = "partial" if (links["missing"] or cli_missing) else part["installed"]
    # The run writes the package entry of this clone: a missing entry or another clone is a change.
    change = entry is None or not part["here"] or installed == "partial"
    return state(installed, active, part["version"], pinned, sources, change=change)


LEGACY_MACOS_PACKAGE = "@amaster.ai/pi-computer-use"
LEGACY_MACOS_PIN = "0.1.46"
LEGACY_MACOS_EXTENSION = "dist/index.js"


def npm_entry(packages, name):
    """Return the first matching Pi package declaration, including its filters, and the version."""
    for entry in packages:
        spec_name, version = pi_npm_parts(source_of(entry))
        if spec_name == name:
            return entry, version
    return None, None


def only_macos_extension(directory, expected):
    """Pi skips hidden files and node_modules, but reads three ignore files before scanning."""
    controls = {"package.json", "index.ts", "index.js"}
    rules = controls | {".gitignore", ".ignore", ".fdignore"}
    names = os.listdir(directory)
    if expected not in names:
        return False
    for name in names:
        if name.lower() in rules:
            return False
        if name == expected or not visible(name):
            continue
        mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
        if stat.S_ISLNK(mode) or (stat.S_ISREG(mode) and name.endswith((".ts", ".js"))):
            return False
        if stat.S_ISDIR(mode):
            # Pi checks one level below extensions for a manifest or index file.
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            try:
                if any(item.lower() in controls for item in os.listdir(child)):
                    return False
            finally:
                os.close(child)
    return True


def macos_layout(profile, name, extension):
    """Return (version, known entry point), or None only for an absent profile copy."""
    with ExitStack() as files:
        def directory(part, parent=None):
            flags = os.O_RDONLY | os.O_DIRECTORY
            fd = os.open(part, flags if parent is None else flags | os.O_NOFOLLOW, dir_fd=parent)
            files.callback(os.close, fd)
            return fd

        try:
            folder = directory(profile)
            for part in ("npm", "node_modules", *name.split("/")):
                folder = directory(part, folder)
        except FileNotFoundError:
            return None

        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open("package.json", flags, dir_fd=folder), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError
        package = parse(data.removeprefix(b"\xef\xbb\xbf"), "package.json")
        if not isinstance(package, dict):
            raise ValueError
        version = package.get("version") if isinstance(package.get("version"), str) else None
        parent, filename = extension.split("/")
        try:
            entries = directory(parent, folder)
            mode = os.stat(filename, dir_fd=entries, follow_symlinks=False).st_mode
        except FileNotFoundError:
            return version, False
        if not stat.S_ISREG(mode):
            raise ValueError
        manifest = package.get("pi")
        declared = manifest.get("extensions") if isinstance(manifest, dict) else None
        direct = declared in ([extension], ["./" + extension])
        auto = parent == "extensions" and declared in (["extensions"], ["./extensions"])
        return version, package.get("name") == name and (direct or auto and only_macos_extension(entries, filename))


def check_macos_sources(packages, profile, component):
    """Check both the migration source and the install destination before writing."""
    replacement, pinned = npm_parts(component["source"]["spec"])
    names = {LEGACY_MACOS_PACKAGE: (LEGACY_MACOS_PIN, LEGACY_MACOS_EXTENSION),
             replacement: (pinned, component["resources"]["extensions"][0])}
    layouts = {}
    for name, (_, extension) in names.items():
        if name == replacement or npm_entry(packages, name)[0] is not None:
            try:
                layouts[name] = macos_layout(profile, name, extension)
            except (OSError, ValueError):
                raise Refusal(f"Cannot check {name} in the profile. Check for links or a bad package.json.") from None

    for index, entry in enumerate(packages):
        source = source_of(entry)
        name, version = pi_npm_parts(source)
        where = f"Check settings.json packages[{index}]."
        if name in names:
            # Pi matches the outer name, but npm installs the alias target's files there.
            spec = (version or "").strip(JS_SPACE)
            if spec[:4].lower() == "npm:":
                target, version = pi_npm_parts("npm:" + spec[4:])
                if target != name:
                    raise Refusal(f"{where} A desktop alias must name the same package.")
            if isinstance(entry, dict) and entry.get("extensions") == []:
                continue  # No file can match, even after a layout change.
            pin, extension = names[name]
            layout = layouts[name]
            if layout is not None:
                if not layout[1]:
                    raise Refusal(f"{where} Unexpected installed layout for {name}. See UPDATE.md.")
                continue
            # Pi can fall back to a global copy with a different path, even at this pin.
            # The replacement keeps its filter. An unclear legacy filter becomes an empty list.
            filtered = isinstance(entry, dict) and ("extensions" in entry or entry.get("autoload", True) is not True)
            if version == pin and (not filtered or macos_extension_enabled(entry, profile, name, extension) is False):
                continue
            raise Refusal(f'{where} Cannot verify the desktop package without a profile copy. '
                          'Set "extensions": [] to keep it off.')
        # A local path, a malformed spec or another alias can mention a desktop package
        # without matching it in Pi. Do not count a sibling such as pi-computer-use-extra.
        if (not source or not source.strip(JS_SPACE) or name == ""
                or any(re.search(re.escape(pkg) + r"(?![a-z0-9._-])", source, re.I) for pkg in names)):
            raise Refusal(f"{where} Cannot identify the package safely for macOS desktop setup.")
    return layouts


def known_macos_filter(entry):
    """Only simple relative patterns for the Mac extension, one directory deep or a basename.

    Pi uses minimatch. Never use our approximate glob matcher to grant desktop access for an
    extended pattern, path expansion, malformed filter or non-boolean autoload value.
    """
    if not isinstance(entry, dict):
        return True
    patterns = entry.get("extensions", [])
    simple = re.compile(r"(?:[+-](?:\./)?|!)?(?:[\w*?-]+/)?[\w.*?-]+", re.ASCII)
    # minimatch rejects patterns longer than 64 KiB (assert-valid-pattern.js).
    return (isinstance(entry.get("autoload", True), bool) and isinstance(patterns, list)
            and all(isinstance(p, str) and len(p) <= 64 * 1024 and simple.fullmatch(p) for p in patterns))


def macos_extension_enabled(entry, profile, name=LEGACY_MACOS_PACKAGE, extension=LEGACY_MACOS_EXTENSION):
    """An unclear legacy filter migrates as disabled. A retained unclear filter stays unknown."""
    if not isinstance(entry, dict):
        return True
    if not known_macos_filter(entry):
        return False if name == LEGACY_MACOS_PACKAGE else None
    root = str(profile / "npm/node_modules" / name)
    path = os.path.join(root, extension)
    patterns = entry.get("extensions")
    if entry.get("autoload") is False:
        return apply_delta([path], patterns or [], root).get(path, False)
    return patterns is None or bool(patterns and apply_patterns([path], patterns, root))


def npm_state(inv, cid, component):
    name, pinned = npm_parts(component["source"]["spec"])
    entry, spec_version = npm_entry(inv.registered, name)
    folder = inv.profile / "npm/node_modules" / name
    if cid == "computer-use-macos":
        legacy = npm_entry(inv.registered, LEGACY_MACOS_PACKAGE)[0]
        registered = inv.registered if entry is not None or legacy is not None else []
        try:
            layouts = check_macos_sources(registered, inv.profile, component)
        except Refusal:
            return state("partial", None, version_pinned=pinned, sources=[inv.settings_path], change=True)
        # Reuse the bounded manifest read. Only a verified profile copy has a known path.
        if entry is None and legacy is not None:
            name, entry = LEGACY_MACOS_PACKAGE, legacy
            folder = inv.profile / "npm/node_modules" / name
        have, known = layouts[name] or (None, False)
        sources = ([inv.settings_path] if entry is not None else []) + ([folder / "package.json"] if have else [])
        if entry is None:
            installed, active = ("partial", False) if layouts[name] else (False, None)
        elif not known:
            installed = "partial"
            active = False if isinstance(entry, dict) and entry.get("extensions") == [] else None
        elif name == LEGACY_MACOS_PACKAGE:
            installed, active = "partial", macos_extension_enabled(entry, inv.profile)
        else:
            installed = True if have else "partial"
            rows = inv.pi.find("extensions", [folder / component["resources"]["extensions"][0]])
            active = any(row["enabled"] for row in rows) if known_macos_filter(entry) else None
        change = installed is not True or have != pinned or spec_version != pinned or legacy is not None
        return state(installed, active, have, pinned, sources, change=change)
    have = version_of(folder)
    files = list(resource_files(component))
    rows = [inv.pi.find(kind, [folder / file]) for kind, file in files]
    found = [row for one in rows for row in one]
    sources = ([inv.settings_path] if entry is not None else []) + ([folder / "package.json"] if have else [])
    if entry is None:
        # Files without a package entry: Pi does not load them.
        installed, active = ("partial", False) if folder.is_dir() else (False, None)
    else:
        # As tree_part: a required file counts when Pi finds it, or when the package offers it and the filter of the
        # entry leaves it out, for example a delta entry (autoload false) that does not name it.
        offered = set()
        if folder.is_dir():
            for kind in {kind for kind, _ in files}:
                offered |= {os.path.realpath(path) for path in manifest_files(str(folder), kind)}
        present = sum(1 for (_, file), row in zip(files, rows) if row or os.path.realpath(folder / file) in offered)
        installed = True if have and present == len(files) else "partial"
        active = any(row["enabled"] for row in found)
    # The registered spec and the installed files are separate facts; the run sets both to the pin.
    change = installed is not True or have != pinned or spec_version != pinned
    return state(installed, active, have, pinned, sources, change=change)


def kit_package_state(inv, cid, component):
    """okknow, servr, artifactr, servr-prompt, heliumpublic, confluence and memory-search: a package entry of the
    profile, a command link and Claude links. The command link of a component is ~/.local/bin/<command> to
    skills/<id>/scripts/<command> of its package; <command> is the id, or the name in COMMAND_NAMES. servr-prompt and
    memory-search have only the package entry."""
    rel = component["source"]["path"]
    part = tree_part(inv, component)
    pinned = version_of(inv.kit / rel)
    sources = list(part["sources"])
    moved = part["entry"] is None or not part["here"]
    if cid in ("servr-prompt", "memory-search"):
        installed = part["installed"]
        return state(installed, part["active"], part["version"], pinned, sources,
                     change=installed == "partial" or (installed is not False and moved))
    command = COMMAND_NAMES.get(cid, cid)
    link = inv.home / ".local/bin" / command
    link_ok = resolves_to(link, inv.kit / rel / f"skills/{cid}/scripts/{command}")
    # As for the CLI links in install.sh: the run keeps a command of
    # another place, for example a link into another clone, so it counts as present and the run does not change it.
    kept = (link.exists() and not link_ok
            and not (link.is_symlink() and link.resolve().is_relative_to(inv.kit.resolve())))
    links = inv.claude_links([inv.kit / rel / item for item in component["resources"]["skills"]])
    sources += ([link] if link.exists() or link.is_symlink() else []) + links["linked"] + inv.off_source(links)
    # The okknow origin and heliumpublic seat settings live in their user config files. The servr and artifactr rows
    # need no config file: the install writes none.
    if cid in ("okknow", "heliumpublic"):
        config = inv.config_dir() / cid / "config.json"
        if config.is_file():
            sources.append(config)
    if part["installed"] is True and (link_ok or kept) and not links["missing"]:
        installed = True
    elif part["installed"] is not False or link_ok or links["linked"]:
        installed = "partial"
    else:
        installed = False
    return state(installed, part["active"], part["version"], pinned, sources,
                 change=installed == "partial" or (installed is not False and moved))


def commandr_state(inv, component):
    """Only a command link. No profile entry or running mode."""
    package = inv.kit / component["source"]["path"]
    script = package / component["resources"]["commands"][0]
    link = inv.home / ".local/bin/commandr"
    version = version_of(package)
    if resolves_to(link, script) and os.access(link, os.X_OK):
        return state(True, None, version, version, [link])
    # Match cli_link_state in install.sh: replace a broken link or a link into this kit only.
    if link.is_symlink() and (not link.exists() or link.resolve().is_relative_to(inv.kit.resolve())):
        return state("partial", None, None, version, [link], change=True)
    kept = link.exists()
    return state(False, None, None, version, [link] if kept else [], installs=not kept)


def agent_mail_state(inv, component):
    """agent-mail: the package entry of the profile, the command copy beside the kit .gitleaks.toml in
    ~/.local/share/tenant-pi/agent-mail, the link ~/.local/bin/agent_mail.py to that copy, and the Claude link of the
    skill. A copy that differs from the kit is a change: the run writes it again. The Claude Code plugin of the hooks
    is not read here."""
    rel = component["source"]["path"]
    part = tree_part(inv, component)
    sources = list(part["sources"])
    copy = inv.home / ".local/share/tenant-pi/agent-mail"
    files = {copy / "agent_mail.py": inv.kit / rel / "agent_mail.py", copy / ".gitleaks.toml": inv.kit / ".gitleaks.toml"}

    def same(dest, src):
        try:
            return not dest.is_symlink() and dest.is_file() and dest.read_bytes() == src.read_bytes()
        except OSError:
            return False
    present = [dest for dest in files if dest.is_file()]
    current = all(same(dest, src) for dest, src in files.items())
    link = inv.home / ".local/bin/agent_mail.py"
    link_ok = resolves_to(link, copy / "agent_mail.py")
    # As agent_mail_link_state of install.sh: the run keeps a command of another place.
    kept = (link.exists() and not link_ok
            and not (link.is_symlink() and link.resolve().is_relative_to(inv.kit.resolve())))
    links = inv.claude_links([inv.kit / rel / item for item in component["resources"]["skills"]])
    sources += present + ([link] if link.exists() or link.is_symlink() else []) + links["linked"] + inv.off_source(links)
    if part["installed"] is True and current and (link_ok or kept) and not links["missing"]:
        installed = True
    elif part["installed"] is not False or present or link_ok or links["linked"]:
        installed = "partial"
    else:
        installed = False
    moved = part["entry"] is None or not part["here"]
    return state(installed, part["active"], part["version"], version_of(inv.kit / rel), sources,
                 change=installed == "partial" or (installed is not False and (moved or not current)))


def agy_state(inv):
    """agy (full edition only): installed and active when the kit rule links and the hooks.json key tenant-kit of this
    kit are in ~/.gemini/config. The off file of `/plain off` counts as the link of style.md. Without that folder agy
    never ran, so the run installs nothing. A kit without the agy package (the core edition) has no agy: the same
    state, and the agy installer is not loaded."""
    config = inv.home / ".gemini/config"
    pinned = version_of(inv.kit / "packages/agy")
    if not config.is_dir() or not edition_has(inv.kit, "agy"):
        return state(False, None, None, pinned, installs=False)
    from scripts import kit_agy
    kit = inv.kit.resolve()

    def off_file(path):
        """True for style.md as the exact off file of `/plain off`: the user turned the plain language rules off, and
        the installer keeps the file. The module agy stays complete; else the installer would clear its selection."""
        try:
            return (path.name == "style.md" and not path.is_symlink() and path.is_file()
                    and path.read_bytes() == (kit / "packages/agy/skills/plain/style-off.md").read_bytes())
        except OSError:
            return False
    links = [config / "rules" / name for name in kit_agy.RULES]
    found = [link for link in links
             if off_file(link)
             or link.is_symlink() and Path(kit_agy.first_hop(link)) == kit / "packages/agy/rules" / link.name]
    hooks = config / "hooks.json"
    data = read_json(hooks)
    commands = kit_agy.commands_of(data.get("tenant-kit")) if isinstance(data, dict) else None
    try:
        words = [shlex.split(command) for command in commands or []]
    except ValueError:
        words = []
    kit_key = bool(words) and all(len(one) == 2 and one[0] == "node" and Path(one[1]).is_relative_to(kit)
                                  for one in words)
    installed = parts(len(found) + kit_key, len(links) + 1)
    return state(installed, True if installed is True else (False if installed else None),
                 pinned if installed else None, pinned, found + ([hooks] if kit_key else []),
                 change=installed == "partial")


def env_path(env, name, home):
    """The path of a file variable as the memory extensions read it (`~` is the home directory), or None."""
    text = (env.get(name) or "").strip()
    if not text:
        return None
    if text == "~" or text.startswith("~/"):
        text = os.path.join(str(home), text[2:])
    return Path(os.path.abspath(text))


def js_string(value):
    """String() of JavaScript for a JSON value that is not an array; ov_bool unwraps the arrays."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        # Only the integral numbers can give a word of OV_TRUE or OV_FALSE ("1", "0"); -0 is "0" in JavaScript.
        return str(int(value)) if isinstance(value, int) or value.is_integer() else repr(value)
    if isinstance(value, dict):
        return "[object Object]"
    return str(value)


def js_text(value):
    """`text` of the AgentCore core: a string that is not empty after String.prototype.trim."""
    return isinstance(value, str) and value.strip(JS_SPACE) != ""


def ov_bool(value, current):
    """coerceKnobValue of OpenViking for a bool: a JSON bool or one of its words after String(), else the value
    stays.

    String([x]) of JavaScript is String(x) and String([null]) is "", so a loop (not a recursion) unwraps one-item
    arrays, at most OV_ARRAY_DEPTH levels; a JSON read gives fewer. Another array gives no word: String([]) is ""
    and the String() of two or more items holds ",".
    """
    if isinstance(value, bool):
        return value
    if value is None:
        return current
    for _ in range(OV_ARRAY_DEPTH):
        if not (isinstance(value, list) and len(value) == 1):
            break
        value = "" if value[0] is None else value[0]
    if isinstance(value, list):
        return current
    word = js_string(value).strip(JS_SPACE).lower()
    return True if word in OV_TRUE else False if word in OV_FALSE else current


def openviking_on(inv, sources):
    """The switch `enabled` of OpenViking: false stops the extension before it registers anything.

    A port of the knob resolution of packages/openviking-pi/shared (loadCredentialFiles, loadPluginSettings,
    resolveKnobs): the `pi` section of ov.conf, then the scalars of the `plugin` section of ovcli.conf, then its
    `plugin.pi` section, then OPENVIKING_MEMORY_ENABLED. Only the key `enabled` is read; no other value of the
    files is kept. Not read: the workspace file .openviking/config.json and the registry, which the extension
    finds from the working directory of the session.
    """
    env = inv.env
    cli_env, ov_env = env_path(env, "OPENVIKING_CLI_CONFIG_FILE", inv.home), env_path(env, "OPENVIKING_CONFIG_FILE", inv.home)
    cli_path = cli_env or inv.home / ".openviking/ovcli.conf"
    ov_path = ov_env or inv.home / ".openviking/ov.conf"
    cli, ov = read_json(cli_path), read_json(ov_path)
    if ov_env is not None and cli_env is None and isinstance(ov, dict) and not isinstance(ov.get("server"), dict) and any(
            isinstance(ov.get(key), str) for key in ("url", "api_key", "account", "account_id", "user", "user_id",
                                                     "actor_peer_id")):
        # An older install named one ovcli.conf with OPENVIKING_CONFIG_FILE.
        cli, cli_path, ov = ov, ov_path, None
    value = True
    layers = []
    if isinstance(ov, dict) and isinstance(ov.get("pi"), dict):
        layers.append((ov_path, ov["pi"]))
    plugin = cli.get("plugin") if isinstance(cli, dict) and isinstance(cli.get("plugin"), dict) else {}
    shared = {key: one for key, one in plugin.items() if not isinstance(one, dict)}
    scoped = plugin.get("pi") if isinstance(plugin.get("pi"), dict) else {}
    layers.append((cli_path, {**shared, **scoped}))
    for path, data in layers:
        found = ov_bool(data.get("enabled"), None)
        if found is not None:
            value = found
            sources.append(path)
    raw = env.get("OPENVIKING_MEMORY_ENABLED")
    if raw:
        value = ov_bool(raw, value)
    return value


def js_integer(value):
    """Number.isInteger of JavaScript for a JSON value."""
    return isinstance(value, int) and not isinstance(value, bool) or isinstance(value, float) and value.is_integer()


def agentcore_id(value):
    return isinstance(value, str) and AC_ID.fullmatch(value) is not None


def agentcore_config_valid(raw):
    """True when validateConfig of packages/agentcore-memory-core accepts the JSON text `raw`.

    A port of parseConfig and validateConfig (src/index.mjs) with validateId (src/ids.mjs). The text, the values
    and the parser message are not kept or printed: the answer is one bool.
    """
    def reject(_):
        raise ValueError("constant")  # JSON.parse refuses NaN and Infinity.

    try:
        value = json.loads(raw, parse_constant=reject)
    except (ValueError, RecursionError):
        return False
    if not isinstance(value, dict) or not set(value) <= AC_FIELDS:
        return False
    config = {"topK": 10, "recallTimeoutMs": 3000, "writeTimeoutMs": 10000, **value}

    def deadline(one):
        return js_integer(one) and 1 <= one <= 600000

    def label(key, pattern):
        return key not in config or isinstance(config[key], str) and pattern.fullmatch(config[key]) is not None

    def texts(membership, key):
        one = membership.get(key)
        return key not in membership or isinstance(one, list) and all(js_text(item) for item in one)

    version, memory, region = config.get("schemaVersion"), config.get("memoryId"), config.get("region")
    if not (js_integer(version) and version == 1 and isinstance(memory, str) and AC_MEMORY_ID.fullmatch(memory)
            and isinstance(region, str) and AC_REGION.fullmatch(region) and label("profile", AC_LABEL)
            and isinstance(config.get("projects"), list)
            and js_integer(config["topK"]) and 1 <= config["topK"] <= 100
            and deadline(config["recallTimeoutMs"]) and deadline(config["writeTimeoutMs"])
            and ("ledgerPath" not in config or js_text(config["ledgerPath"])) and label("hostLabel", AC_LABEL)
            and agentcore_id(config.get("actorId"))):
        return False
    seen = set()
    for membership in config["projects"]:
        if not (isinstance(membership, dict) and set(membership) <= AC_MEMBERSHIP_FIELDS
                and isinstance(membership.get("role"), str) and membership["role"] in AC_ROLES
                and texts(membership, "remotes") and texts(membership, "directories")
                and agentcore_id(membership.get("projectId")) and membership["projectId"] not in seen):
            return False
        seen.add(membership["projectId"])
    return True


def agentcore_on(inv, sources):
    """loadConfig of packages/agentcore-memory-core: AGENTCORE_MEMORY_DISABLE=1, no config, or a config that the
    core rejects registers nothing (registerAgentCore of packages/agentcore-pi/runtime.mjs).

    The config comes from AGENTCORE_MEMORY_CONFIG, else the file AGENTCORE_MEMORY_CONFIG_FILE, else
    <XDG_CONFIG_HOME or ~/.config>/agentcore-memory/config.json. The chosen config is checked with
    agentcore_config_valid; a lower source does not replace a chosen config that is not valid.
    """
    env = inv.env
    if env.get("AGENTCORE_MEMORY_DISABLE") == "1":
        return False
    inline = env.get("AGENTCORE_MEMORY_CONFIG")
    if js_text(inline):
        return agentcore_config_valid(inline)
    named = env.get("AGENTCORE_MEMORY_CONFIG_FILE")
    named = named if js_text(named) else ""
    if named and not os.path.isabs(named):
        # The core reads a relative path from the working directory of the session; this script cannot read it.
        return True
    base = env.get("XDG_CONFIG_HOME") or ""
    path = Path(named) if named else (Path(base) if js_text(base) and os.path.isabs(base) else inv.home / ".config") \
        / "agentcore-memory/config.json"
    # A named file that cannot be read makes the core throw; a missing default file is no config.
    if not path.is_file():
        return False
    try:
        # readFileSync(path, "utf8") of Node: the bytes as UTF-8 with replacement, a byte order mark kept.
        raw = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return False
    sources.append(path)
    return agentcore_config_valid(raw)


def manual_state(inv, cid, component):
    """openviking and agentcore: a package entry that the user adds; a file entry loads as one extension.

    Active also needs the own switch of the extension: openviking_on and agentcore_on. The extension reads the
    environment of Pi; this script reads its own environment, which a launcher started from the same shell passes on.
    """
    rel = component["source"]["path"]
    part = tree_part(inv, component)
    pinned = version_of(inv.kit / rel)
    root = part["root"]
    sources = list(part["sources"])
    if part["installed"] is False or root is None:
        return state(part["installed"], part["active"], part["version"], pinned, sources)
    on = (openviking_on if cid == "openviking" else agentcore_on)(inv, sources)
    package = root.parent if root.is_file() else root
    deps = package / "node_modules" if cid == "openviking" else package.parent / "agentcore-memory-core/node_modules"
    installed = part["installed"] if deps.is_dir() else "partial"
    return state(installed, part["active"] and on, part["version"], pinned, sources)


def walkr_files(kit, home, names):
    """({name: text of the skill file}, {name: text of the prompt file}) that the Walkr setup writes now.

    The texts follow installSkills of packages/walkr/src/setup.js: the same placeholders in the same order.
    """
    repository = (kit / "packages/walkr").resolve()
    quote = lambda path: "'" + str(path).replace("'", "'\\''") + "'"  # noqa: E731 (posixQuote of setup.js)
    skills, prompts = {}, {}
    for name in names:
        text = read_text(repository / "skills" / name / "SKILL.md")
        if text is not None:
            for placeholder, file in WALKR_COMMANDS:
                text = text.replace(placeholder, "node " + quote(repository / "src" / file))
            skills[name] = text.replace("{{REPOSITORY}}", str(repository))
        template = read_text(repository / "prompts" / f"{name}.md")
        if template is not None:
            skill_file = os.path.join(os.path.abspath(str(home)), ".agents", "skills", name, "SKILL.md")
            prompts[name] = template.replace("{{SKILL_FILE}}", json.dumps(skill_file, ensure_ascii=False))
    return skills, prompts


def walkr_state(inv, cid, component):
    src = inv.kit / component["source"]["path"] / "src"
    names = [Path(item).name for item in inv.components["walkr"]["resources"]["skills"]]
    pinned = version_of(inv.kit / component["source"]["path"])
    skills, prompts = walkr_files(inv.kit, inv.home, names)
    if cid == "walkr":
        links = [inv.home / ".local/bin" / command for command, file in WALKR_LINKS if
                 resolves_to(inv.home / ".local/bin" / command, src / file)]
        present, stale, receipts = [], False, []
        for root in inv.walkr_roots:
            receipt = read_json(inv.home / root / ".walkr-setup.json")
            files = receipt.get("files") if isinstance(receipt, dict) and receipt.get("version") == 1 else None
            if isinstance(files, dict):
                receipts.append(inv.home / root / ".walkr-setup.json")
                # A record that still names a skill of a retired mode: the next setup removes that file.
                stale |= any(f"skills/{command}/SKILL.md" in files for command, _ in WALKR_RETIRED)
            for name in names:
                path = inv.home / root / "skills" / name / "SKILL.md"
                text = read_text(path)
                if text is None:
                    continue
                present.append(path)
                # A file that the setup did not record, or a text for another clone, is stale.
                stale |= text != skills.get(name) or not isinstance(files, dict) or f"skills/{name}/SKILL.md" not in files
        # A link of this kit for a retired command: the next run of install.sh removes it.
        stale |= any(resolves_to(inv.home / ".local/bin" / command, src / file) for command, file in WALKR_RETIRED)
        installed = parts(len(links) + len(present), len(WALKR_LINKS) + len(names) * len(inv.walkr_roots))
        rows = [row for name in names for row in inv.pi.find("skills", [inv.home / ".agents/skills" / name / "SKILL.md"])]
        active = any(row["enabled"] for row in rows) if rows else (False if installed is not False else None)
        version = version_of(links[0].resolve().parent.parent) if links else None
        return state(installed, active, version, pinned, links + present + receipts,
                     change=installed == "partial" or stale)
    folder = inv.profile / "prompts"
    files = [folder / f"{name}.md" for name in names if (folder / f"{name}.md").is_file()]
    stale = any(read_text(path) != prompts.get(path.stem) for path in files)
    installed = parts(len(files), len(names))
    rows = [row for path in files for row in inv.pi.find("prompts", [path])]
    active = any(row["enabled"] for row in rows) if files else None
    record = inv.profile / ".walkr-setup.json"
    return state(installed, active, None, None, files + ([record] if record.is_file() else []),
                 change=installed == "partial" or stale)


def memory_state(inv):
    """The memory viewer (packages/memory): installed when its dependencies are in the package folder, as install.sh
    --with memory leaves them. servr, the local server of the servr module, starts it; it has no switch of its own.
    The package holds no Pi resource, so it is a catalog item and no manifest component."""
    package = inv.kit / MEMORY_PACKAGE
    present = [package / "node_modules" / one / "package.json" for one in MEMORY_DEPENDENCIES]
    found = [path for path in present if path.is_file()]
    installed = parts(len(found), len(present))
    return state(installed, True if installed is True else (False if installed else None), version_of(package),
                 version_of(package), [package] if found else [], change=installed == "partial")


def aws_state(inv, cid, component):
    """An AWS row: the skills entries of the kit clone in settings.json and, for aws-core, the kit entry aws-mcp.

    Installed: each skills entry of the row is present and Pi finds skills below it (with aws-core, the kit entry
    aws-mcp counts as a part when one MCP file of the profile holds it as kit-aws.json records it). A skills entry of the user for the same
    folders of another clone counts as present; the run keeps it unless --adopt-aws. `owned` is true when the
    kit wrote a part: a run that leaves the row out removes those parts.

    Links to the skill folders of the row in the hermes project stores of the profile (kit_aws.project_links) register
    the row too: it is installed and on, also with no skills entry. Pi loads those skills only in the linked projects.
    A row that the last run turned off (`chosen` of kit-aws.json, kit_aws.record_choice) is not registered by them.
    """
    url, commit = component["source"]["url"], component["source"]["commit"]
    clone = kit_aws.clone_dir(inv.home, url)
    head = kit_aws.head_of(clone)
    entries = strings(inv.settings.get("skills")) or []
    wanted = kit_aws.expected_skills(clone, component)
    present = [one for one in wanted if one in entries]
    theirs = kit_aws.user_skills(entries, clone, component)
    folders = [posix(one) for one in (present or theirs)]
    rows = [row for row in inv.pi.rows if row["kind"] == "skills" and any(
        row["posix"].startswith(folder.rstrip("/") + "/") for folder in folders)]
    linked = kit_aws.project_links(inv.profile, kit_aws.skill_folders(clone, component))
    try:
        # The kit leaves the links in place: after a run that turned the row off, they do not register it.
        if kit_aws.chosen_rows(inv.profile).get(cid) is False:
            linked = {}
    except kit_aws.Refusal:
        pass
    registered = bool(present or theirs or linked)
    sources = [inv.settings_path] if present or theirs else []
    sources += [inv.profile / "projects-memory" / project / "skills" for project in sorted(linked)]
    # A skills entry counts when Pi finds skills below it; the entries of the user count as all of them, and so do
    # the project links.
    found = len(wanted) if linked else (len(wanted) if theirs or present == wanted else len(present)) if rows else 0
    total = len(wanted)
    mcp_kit, mcp_change = False, False
    if cid == "aws-core":
        try:
            record = kit_aws.recorded_mcp(inv.profile)
        except kit_aws.Refusal:
            record = {}
        for path in kit_aws.mcp_files(inv.profile):
            data = read_json(path)
            entry = data.get("mcpServers", {}).get(kit_aws.SERVER) if isinstance(data, dict) and isinstance(
                data.get("mcpServers"), dict) else None
            if kit_aws.mcp_owned(record, path, entry):
                mcp_kit = True
                sources.append(path)
                try:
                    mcp_change |= path.name != "mcp.json" or entry != kit_aws.kit_entry(clone)
                except kit_aws.Refusal:
                    mcp_change = True
        found, total = found + mcp_kit, total + mcp_kit
    if not registered and not mcp_kit:
        return {**state(False, None, None, commit[:7], sources), "owned": False}
    installed = parts(found, total) or "partial"
    active = bool(linked) or any(row["enabled"] for row in rows)
    version = head[:7] if (present or linked) and head else None
    change = (bool(present) and (head != commit or present != wanted)) or (bool(linked) and head != commit) or (
        mcp_change) or (bool(theirs) and inv.adopt)
    return {**state(installed, active, version, commit[:7], sources, change=change),
            "owned": bool(present) or mcp_kit}


def aws_claude_state(inv, modules):
    """The Claude Code parts of the AWS rows that the kit record names: the plugins of the kit marketplace (the
    folder of the kit clone) and the skill link of aws-emulator. A kit without the Claude Code part of kit_aws
    (scripts/kit_aws_claude.py, the core edition) has none of them."""
    rows = kit_aws.components(inv.manifest)
    url, commit = kit_aws.source(rows)
    part = kit_aws.claude_part()
    if not part:
        return state(False, None, None, commit[:7], [], installs=False)
    clone = kit_aws.clone_dir(inv.home, url)
    name = part.marketplace_name(clone)
    record_path = part.claude_record_path(inv.home)
    record = part.read_claude_record(inv.home)
    owned = record.get("plugins") if isinstance(record.get("plugins"), dict) else {}
    records = inv.claude / "plugins/installed_plugins.json"
    markets = inv.claude / "plugins/known_marketplaces.json"
    ours = part.known_marketplace(inv.home, name) == str(clone)
    shas = part.installed_shas(inv.home) if ours else {}
    ids = {cid: f"{kit_aws.plugin_of(one)}@{name}" for cid, one in rows.items() if kit_aws.plugin_of(one)}
    present = [plugin for plugin in ids.values() if plugin in shas and plugin in owned]
    link, target = part.emulator_link(inv.home, clone)
    linked = record.get("link") == {"path": str(link), "target": str(target)} and link.is_symlink() and (
        os.readlink(link) == str(target))
    claude_settings = read_json(inv.claude / "settings.json")
    enabled = claude_settings.get("enabledPlugins") if isinstance(claude_settings, dict) else None
    enabled = enabled if isinstance(enabled, dict) else {}
    sources = [markets] if ours else []
    sources += [records] if present else []
    sources += [record_path, link] if linked else []
    wanted = [ids[cid] for cid in modules if cid in ids]
    want_link = "aws-emulator" in modules and "aws-core" not in modules
    change = any(shas[plugin] != commit for plugin in present) or any(plugin not in present for plugin in wanted) or any(
        plugin not in wanted for plugin in present) or want_link != linked
    installed = True if present or linked else "partial" if ours else False
    version = next((str(shas[plugin])[:7] for plugin in present if shas[plugin]), None)
    active = any(enabled.get(plugin) is True for plugin in present) or linked if present or linked else None
    return state(installed, active, version, commit[:7], sources, change=change)


def resolve_tools(entries):
    """getDefaultTools of Pi 1.5.2: plain names replace the default tools, then `+name` adds and `-name` removes a
    tool, in the order of the list. No key gives the default tools; a value that is not a list gives none."""
    if entries is None:
        return list(DEFAULT_TOOLS)
    entries = [one for one in entries if isinstance(one, str)] if isinstance(entries, list) else []
    modifier = lambda one: one.startswith(("+", "-"))  # noqa: E731
    plain = [one for one in entries if not modifier(one)]
    tools = list(plain if plain or not entries else DEFAULT_TOOLS)
    for one in filter(modifier, entries):
        name = one[1:]
        if one.startswith("+") and name and name not in tools:
            tools.append(name)
        elif one.startswith("-") and name in tools:
            tools.remove(name)
    return tools


def codemode_of(tools, extensions, config, profile):
    """(installed, active) of the combined item for one defaultTools value, one extensions list and mcp.json.

    The order of Pi: the resolved defaultTools, then the automatic activation of the MCP extension (an enabled
    server with codemode exposure, unless autoEnableCodemode is false), then the builtin switches.
    """
    builtins = {name: overrides_enable(BUILTIN + name, extensions, profile) for name in ("mcp", "codemode")}
    servers = config.get("mcpServers") if isinstance(config, dict) and isinstance(config.get("mcpServers"), dict) else {}

    def codemode_server(entry):
        # An enabled server with `codemode` exposure; `codemode` is the default (dist/extensions/mcp/index.js).
        if not isinstance(entry, dict) or entry.get("enabled") is False:
            return False
        if not isinstance(entry.get("command"), str) and not isinstance(entry.get("url"), str):
            return False
        exposure = entry.get("exposure", "codemode")
        more = entry.get("toolExposure") if isinstance(entry.get("toolExposure"), dict) else {}
        return exposure == "codemode" or "codemode" in more.values()
    named = "codemode" in resolve_tools(tools)
    automatic = (builtins["mcp"] and isinstance(config, dict) and config.get("autoEnableCodemode") is not False
                 and any(codemode_server(entry) for entry in servers.values()))
    installed = named or automatic
    # The combined item needs both builtins: -builtin:mcp stops the MCP client, -builtin:codemode the tool.
    return installed, (builtins["mcp"] and builtins["codemode"]) if installed else None


def codemode_state(inv):
    """The MCP client of Pi with codemode: the codemode tool of defaultTools, or one that Pi turns on by itself.

    The plan compares the state now with the state after the mcp-codemode step of install.sh. That step adds
    `+codemode` (or `codemode` to a list of plain names) only when the list has no `+codemode` and no `codemode`
    entry, so a later `-codemode` stays, and the item stays off. With mcp-adapter.json, while the adapter is selected
    or no mcp.json exists, the step also converts the adapter servers (scripts/mcp_to_native.py --profile).
    """
    tools = inv.settings.get("defaultTools")
    extensions = strings(inv.settings.get("extensions")) or []
    native = inv.profile / "mcp.json"
    config = read_json(native)
    installed, active = codemode_of(tools, extensions, config, str(inv.profile))
    after_extensions = [entry for entry in extensions if entry not in ("-builtin:mcp", "-builtin:codemode")]
    after_tools = tools
    if tools is None:
        after_tools = ["+codemode"]
    elif isinstance(tools, list) and not {"+codemode", "codemode"} & {one for one in tools if isinstance(one, str)}:
        additive = tools and all(isinstance(one, str) and one[:1] in ("+", "-") for one in tools)
        after_tools = tools + ["+codemode" if additive else "codemode"]
    adapter = any(map(mcp_to_native.is_adapter, inv.settings.get("packages", [])))
    adapter_file = inv.profile / "mcp-adapter.json"
    convert = adapter_file.is_file() and (adapter or not native.exists())
    after_config = config
    if convert:
        try:
            after_config = mcp_to_native.convert(read_json(adapter_file))[0]
        except ValueError:
            pass
    after = codemode_of(after_tools, after_extensions, after_config, str(inv.profile))
    sources = ([inv.settings_path] if tools is not None or extensions else []) + ([native] if native.is_file() else [])
    sources += [adapter_file] if convert else []
    return {**state(installed, active, sources=sources,
                    change=after_tools != tools or after_extensions != extensions or adapter or convert,
                    installs=after[1] is True), "migrate": adapter or convert}


def plugin_state(inv):
    record_path = inv.claude / "plugins/installed_plugins.json"
    records = read_json(record_path)
    entries = records.get("plugins", {}).get(PLUGIN) if isinstance(records, dict) and isinstance(records.get("plugins"), dict) else None
    entry = entries[0] if isinstance(entries, list) and entries and isinstance(entries[0], dict) else None
    settings_path = inv.claude / "settings.json"
    claude_settings = read_json(settings_path)
    enabled = claude_settings.get("enabledPlugins", {}).get(PLUGIN) if isinstance(claude_settings, dict) and isinstance(
        claude_settings.get("enabledPlugins"), dict) else None
    pinned = npm_parts(inv.components["computer-use"]["source"]["spec"])[1]
    version = entry.get("version") if entry and isinstance(entry.get("version"), str) else None
    sources = ([record_path] if entry else []) + ([settings_path] if isinstance(enabled, bool) else [])
    return state(entry is not None, enabled if isinstance(enabled, bool) else None, version, pinned, sources)


def dummies_state(inv):
    path = inv.config_dir() / "dummies-skill/state.json"
    data = None if path.is_symlink() else read_json(path)
    on = isinstance(data, dict) and data.get("pi") == "on"
    blocks = [inv.profile / name for name in PI_CONTEXT_FILES
              if has_lines(inv.profile / name, DUMMIES_BEGIN, DUMMIES_END)]
    sources = ([path] if isinstance(data, dict) else []) + blocks
    # The switch is shared by all profiles; without the autostart block of this profile no session reads it.
    return state(bool(blocks), bool(blocks) and on, sources=sources, change=not (blocks and on))


def startup_files(inv):
    zdotdir = inv.env.get("ZDOTDIR") or ""
    return {"bash": inv.home / ".bashrc", "zsh": (Path(zdotdir) if os.path.isabs(zdotdir) else inv.home) / ".zshrc"}


def shell_state(inv, shell):
    """The named launcher block and the shared pi and pi-core aliases."""
    present = []
    files = startup_files(inv)
    change = shell in files
    for key, path in files.items():
        old = read_text(path)
        if old is None:
            continue
        try:
            outside, block, installed, clash = kit_commands.shell_blocks(old, inv.home, inv.name)
        except ValueError:
            continue
        if installed:
            present.append(path)
        if key == shell:
            change = clash or old != outside + block
    return state(bool(present), None, sources=present, change=change)


def launcher_state(inv, runtime, shell=None):
    """The launcher works when its file and its runtime are executable and it binds this profile.

    The run rewrites it when a line that install.sh writes for this profile, runtime and shell is missing.
    """
    path, marked, recorded, text = inv.launcher()
    if not marked:
        return state(False)
    lines = set(text.splitlines())
    bound = "export PI_CODING_AGENT_DIR=" + shlex.quote(str(inv.profile)) in lines
    works = (os.access(path, os.X_OK) and bound and recorded is not None and os.path.isfile(recorded)
             and os.access(recorded, os.X_OK) and not kit_commands.is_wrapper(Path(recorded), inv.home, inv.name))
    # The setup line names the installer of this kit, the profile and the shell of the install; a launcher from
    # before --setup, or from before the shell pass, lacks it. The shell is the one of the run, which rewrites the
    # launcher with it. A run without bash or zsh writes no launcher and selects no launcher row: either value matches.
    setup = "    exec /bin/sh " + shlex.quote(str(inv.kit / "install.sh")) + " --upgrade " + inv.name + " --shell "
    setups = [setup + one + ' "$@" ;;' for one in ((shell,) if shell in ("bash", "zsh") else ("bash", "zsh"))]
    expected = ["unset PI_CODING_AGENT_SESSION_DIR",
                '      set -- --extension "$tenant_chat_extension" "$@"']
    if runtime is not None:
        credsync = shlex.quote(str(inv.kit / "packages/tenantext/skills/herdr/scripts/credsync-launch.sh"))
        account = shlex.quote(str(inv.kit / "packages/tenantext/scripts/account.mjs"))
        expected += [kit_commands.path_line(inv.home, runtime), "  account)",
                     "    exec node " + account + " " + shlex.quote(str(runtime)) + " " + inv.name + ' "$@" ;;',
                     "  exec /bin/sh " + credsync + " " + shlex.quote(str(runtime)) + ' "$@"',
                     "exec " + shlex.quote(str(runtime)) + ' "$@"']
    defaults = runtime is not None and kit_commands.current(inv.home, inv.name, runtime)
    return state(True, works, sources=[path], change=not works or not defaults or any(line not in lines for line in expected)
                 or not any(line in lines for line in setups))


# ---------------------------------------------------------------------------
# Runtime versions, the selection and the plan.
# ---------------------------------------------------------------------------

def run_time(inv, runtime):
    """R for Pi (the runtime of the run), Node and Python."""
    pins = inv.manifest["runtime"]
    try:
        if runtime is not None:
            report = check_runtime.check(pins, {"pi": str(runtime)})
        else:
            # No runtime file: Pi is missing for this run, also when another pi is on PATH.
            report = check_runtime.check(pins, None, which=lambda command: None if command == "pi" else shutil.which(command))
    except Invalid as error:
        raise Refusal(f"runtime probe: {error}") from None
    return {key: {field: value.get(field) for field in ("installed", "required", "status")}
            for key, value in report.items()}


def modules_of(text, rows=None):
    """The module names of a --with value, as install.sh reads it. install.sh checks the platform itself."""
    names = [one.strip() for one in text.split(",")]
    if names == ["all"]:
        desktop = [] if platform.system() == "Darwin" else ["computer-use"]
        return ["wiki", "hermes", "mcp-codemode", *desktop, "okknow", "servr", "heliumpublic", "walkr", "memory"]
    if "all" in names:
        raise Refusal("all stands alone")
    if names == ["none"]:
        return []
    unknown = [one for one in names if one not in MODULES]
    if unknown:
        raise Refusal("unknown optional module: " + ", ".join(unknown))
    if rows:
        try:
            kit_aws.check(rows, [one for one in names if one in rows])
        except kit_aws.Refusal as error:
            raise Refusal(str(error)) from None
    return names


def plan_of(found, selected, removed):
    """What the run does to the item. The plan repairs and updates parts and leaves each own switch as it is, so an
    upgrade can have active false. The plan is not the selection: the TUI starts each selection from `active`."""
    installed, active = found["installed"], found["active"]
    if removed and installed is not False:
        return "remove"
    if selected and installed is False:
        return "install" if found["installs"] else "skip"
    if selected and (found["change"] or installed == "partial"):
        return "upgrade"
    if installed is False or active is False:
        # Absent, or present with its switch off: the run leaves it that way.
        return "skip"
    return "keep"


def inventory(kit, profile, home, name, env, modules=None, shell=None, dummies=False, plugin=False, runtime=None,
              claude_aws=False, adopt=False):
    try:
        kit_commands.check_isolation(home, profile)
        if shell in ("bash", "zsh"):
            kit_commands.check_core_command(home, name)
    except (OSError, ValueError, RuntimeError) as error:
        raise Refusal(str(error)) from None
    inv = Inventory(kit, profile, home, name, env, adopt)
    _, marked, _, text = inv.launcher()
    # The runtime: --runtime, else the choice that the launcher records (install.sh reads it for an upgrade), else pi.
    recorded = next((line[len(LAUNCHER_RUNTIME):] for line in text.splitlines() if line.startswith(LAUNCHER_RUNTIME)),
                    None) if marked else None
    try:
        run_path = kit_commands.runtime_path(runtime if runtime is not None else recorded or "pi", home, name,
                                             required=runtime is not None)
    except (OSError, ValueError, RuntimeError) as error:
        raise Refusal(str(error)) from None
    times = run_time(inv, run_path)
    inv.resolve()
    states = {}
    # An item of a part that this clone does not hold reads nothing: the core edition reads no file of Claude Code.
    missing = edition_absent(inv.kit)
    for item in inv.catalog["items"]:
        cid = item["name"]
        component = inv.components.get(cid)
        if cid in missing:
            states[cid] = None
        elif cid == "core":
            found = times["pi"]["status"] != "missing"
            states[cid] = state(found, True if found else None, times["pi"]["installed"], inv.manifest["runtime"]["piVersion"],
                                [run_path] if found and run_path else [])
        elif cid == "model-routing":
            found = times["pi"]["status"] != "missing"
            chosen = bool(inv.settings.get("defaultModel") or inv.settings.get("defaultProvider"))
            states[cid] = state(found, chosen if found else None, sources=[inv.settings_path] if chosen else [])
        elif component and component["source"] == {"kind": "tree", "path": "packages/tenantext"}:
            states[cid] = tenantext_state(inv, cid, component)
        elif component and component["source"]["kind"] == "npm":
            states[cid] = npm_state(inv, cid, component)
        elif component and component["source"]["kind"] == "git":
            states[cid] = aws_state(inv, cid, component)
        elif cid == "claude-aws-plugins":
            states[cid] = None
        elif cid in ("okknow", "servr", "artifactr", "servr-prompt", "heliumpublic", "confluence", "memory-search"):
            states[cid] = kit_package_state(inv, cid, component)
        elif cid == "commandr":
            states[cid] = commandr_state(inv, component)
        elif cid == "agent-mail":
            states[cid] = agent_mail_state(inv, component)
        elif cid in MANUAL:
            states[cid] = manual_state(inv, cid, component)
        elif cid in ("walkr", "walkr-prompts"):
            states[cid] = walkr_state(inv, cid, component)
        elif cid == "memory":
            states[cid] = memory_state(inv)
        elif cid == "agy":
            states[cid] = agy_state(inv)
        elif cid == "mcp-codemode":
            states[cid] = codemode_state(inv)
        elif cid == "claude-code-plugin":
            states[cid] = plugin_state(inv)
        elif cid == "dummies":
            states[cid] = dummies_state(inv)
        elif cid == "shell-rc":
            states[cid] = shell_state(inv, shell)
        elif cid == "launcher":
            states[cid] = launcher_state(inv, run_path, shell)
        else:
            raise Refusal(f"no state rule for the catalog item {cid}")
    explicit = modules is not None
    if modules is None:
        # Without --with: an upgrade that keeps the optional modules of the profile.
        modules = [one for one in MODULES if one != "questions" and states[one] is not None
                   and states[one]["installed"] is not False]
    # The Claude Code AWS plugins follow the AWS rows of the run.
    states["claude-aws-plugins"] = aws_claude_state(inv, modules)
    # The aws-mcp entry that the run of these modules writes (the rule of kit_aws.mcp_plan) is a change of aws-core.
    core = inv.components.get("aws-core")
    if core and "aws-core" in modules and states["aws-core"]["installed"] is not False:
        try:
            steps = kit_aws.mcp_plan(inv.profile, kit_aws.clone_dir(inv.home, core["source"]["url"]), modules,
                                     inv.adopt, core["source"]["commit"])
        except (kit_aws.Refusal, OSError):
            steps = []
        states["aws-core"]["change"] |= any(action == "write" for _, action, _, _ in steps)
    selected = {"core", "model-routing", "questions"}
    selected |= {cid for cid, component in inv.components.items()
                 if component["source"] == {"kind": "tree", "path": "packages/tenantext"}}
    for module in modules:
        selected.update(MODULE_ITEMS.get(module, (module,)))
    if states["mcp-codemode"]["migrate"]:
        selected.add("mcp-codemode")
    if dummies:
        selected.add("dummies")
    if plugin and inv.claude_edition and "computer-use" in modules and inv.claude.is_dir() and shutil.which("claude"):
        selected.add("claude-code-plugin")
    aws_rows = [cid for cid, one in inv.components.items() if one["source"]["kind"] == "git"]
    claude_aws = claude_aws and inv.claude.is_dir() and shutil.which("claude") is not None
    if claude_aws and any(one in modules for one in aws_rows):
        selected.add("claude-aws-plugins")
    if shell in ("bash", "zsh"):
        selected |= {"shell-rc", "launcher"}
    # An AWS row that the kit installed and that an explicit selection leaves out: the run removes its kit parts.
    removed = {cid for cid in aws_rows if explicit and cid not in modules and states[cid].get("owned")}
    if claude_aws and not any(one in modules for one in aws_rows):
        removed.add("claude-aws-plugins")
    items = []
    absent = edition_absent(inv.kit)
    for item in inv.catalog["items"]:
        cid = item["name"]
        if cid in absent:
            continue
        found = states[cid]
        plan = plan_of(found, cid in selected and cid not in ("core", "model-routing"), cid in removed)
        items.append({"name": cid, "group": item["group"], "installed": found["installed"], "active": found["active"],
                      "version_installed": found["version_installed"], "version_pinned": found["version_pinned"],
                      "state_source": found["state_source"], "plan": plan})
    return {"profile": str(profile), "runtime": times, "items": items}, inv.catalog, inv.components


# ---------------------------------------------------------------------------
# The boxed table.
# ---------------------------------------------------------------------------

UNICODE = {"box": "╭╮╰╯│─├┤┌┐└┘", "yes": "●", "partial": "◐", "no": "○", "none": "–", "ellipsis": "…", "arrow": "→",
           "plan": {"install": "+", "upgrade": "↑", "keep": "=", "remove": "−", "skip": "·"},
           "status": {"match": "✓", "untested_in_range": "~", "mismatch": "✗", "missing": "–", "unparsed": "?"}}
ASCII = {"box": "++++|-++++++", "yes": "Y", "partial": "P", "no": "N", "none": "-", "ellipsis": "...", "arrow": ">",
         "plan": {"install": "+", "upgrade": "^", "keep": "=", "remove": "-", "skip": "."},
         "status": {"match": "ok", "untested_in_range": "~", "mismatch": "x", "missing": "-", "unparsed": "?"}}
COLORS = {"green": "32", "yellow": "33", "red": "31", "dim": "2", "bold": "1"}
TONE = {True: "green", "partial": "yellow", False: "dim", None: "dim",
        "install": "green", "upgrade": "yellow", "keep": "dim", "remove": "red", "skip": "dim",
        "match": "green", "untested_in_range": "yellow", "mismatch": "red", "missing": "dim", "unparsed": "yellow"}
# Fixed column widths of a section row; the About column takes the rest of the line.
COLUMNS = (("Inst", 4), ("Act", 3), ("Version", 13), ("Plan", 9))


class Table:
    """Boxed lines of a fixed width. Each glyph and character of the text is one column wide."""

    def __init__(self, width, color, glyphs):
        self.width, self.inner, self.color, self.g = width, width - 4, color, glyphs

    def paint(self, text, tone):
        return f"\x1b[{COLORS[tone]}m{text}\x1b[0m" if self.color and tone and text.strip() else text

    def cut(self, text, width):
        if len(text) <= width:
            return text.ljust(width)
        return (text[:max(0, width - len(self.g["ellipsis"]))] + self.g["ellipsis"])[:width]

    def top(self, title, rounded=True):
        b = self.g["box"]
        left, right = (b[0], b[1]) if rounded else (b[8], b[9])
        fill = b[5] * max(0, self.width - 5 - len(title))
        return self.paint(left + b[5], "dim") + " " + self.paint(title, "bold") + " " + self.paint(fill + right, "dim")

    def bottom(self, rounded=True):
        b = self.g["box"]
        left, right = (b[2], b[3]) if rounded else (b[10], b[11])
        return self.paint(left + b[5] * (self.width - 2) + right, "dim")

    def rule(self):
        b = self.g["box"]
        return self.paint(b[6] + b[5] * (self.width - 2) + b[7], "dim")

    def line(self, segments):
        """One boxed line from (text, tone) segments. A line that is too long loses its colors and is cut."""
        plain = "".join(text for text, _ in segments)
        if len(plain) > self.inner:
            plain = self.cut(plain, self.inner)
            segments = [(plain, segments[0][1])]
        bar = self.paint(self.g["box"][4], "dim")
        return f"{bar} " + "".join(self.paint(text, tone) for text, tone in segments) + " " * (self.inner - len(plain)) + f" {bar}"

    def cells(self, cells):
        """One boxed line from (text, width, tone) cells with one space between them; the last cell takes the rest."""
        segments, used = [], 0
        for index, (text, width, tone) in enumerate(cells):
            last = index == len(cells) - 1
            width = max(0, self.inner - used - (0 if last else 1)) if last else min(width, max(0, self.inner - used))
            segments.append((self.cut(text, width), tone))
            if not last:
                segments.append((" ", None))
            used += width + (0 if last else 1)
        return self.line(segments)


def short_path(path, home):
    text, base = str(path), str(home)
    return "~" + text[len(base):] if base not in ("", "/") and (text == base or text.startswith(base + "/")) else text


def mark(glyphs, value):
    return glyphs["yes"] if value is True else glyphs["partial"] if value == "partial" else glyphs["no"] if value is False \
        else glyphs["none"]


def version_cell(item, tree, arrow):
    """The version of a row: the installed version, `old→pin` on a difference, `→pin` for an install, else empty."""
    have, pin = item["version_installed"], item["version_pinned"]
    if have and pin and have != pin:
        return f"{have}{arrow}{pin}"
    if tree:
        # A tree package is this clone: its version is the version of the clone.
        return ""
    if have:
        return have
    return f"{arrow}{pin}" if pin and item["plan"] in ("install", "upgrade") else ""


def wrap(words, width):
    lines, line = [], ""
    for word in words:
        # A full line ends with a comma, so it holds one column less.
        if line and len(line) + 2 + len(word) > width - 1:
            lines.append(line + ",")
            line = word
        else:
            line = f"{line}, {word}" if line else word
    return lines + ([line] if line else [])


def render(data, catalog, components, home, width, color, glyphs, off=None):
    """The boxed table: a runtime box, one box for each catalog group, the plan box and a legend. `off` is the
    result of kit_skills_off.read: the plan box names each skill of the off record, which the run does not link."""
    table, g = Table(width, color, glyphs), glyphs
    out = [table.top("tenant-pi inventory")]
    new = "" if Path(data["profile"]).is_dir() else "  (new profile)"
    out.append(table.line([("Profile  " + short_path(data["profile"], home) + new, None)]))
    segments = [("Runtime", None)]
    for key, label in (("pi", "pi"), ("node", "node"), ("python", "python")):
        found = data["runtime"][key]
        segments += [(f"  {label} {found['installed'] or ''}".rstrip() + " ", None),
                     (g["status"][found["status"]], TONE[found["status"]])]
    out += [table.line(segments), table.bottom()]
    name_width = max(len(item["name"]) for item in data["items"])
    header = [("Name", name_width, "bold"), *((title, size, "bold") for title, size in COLUMNS), ("About", 0, "bold")]
    # The About column shows what the item does: the start of its description.
    # The one filter of the catalog texts (kit_tui.edition_text, text() of packages/servr/server/edition.py).
    edition = kit_tui.edition_text()
    about = {item["name"]: edition(item.get("description", "")) for item in catalog["items"]}
    for group in catalog["groups"]:
        rows = [item for item in data["items"] if item["group"] == group["id"]]
        if not rows:
            continue
        out += [table.top(group["title"], rounded=False), table.cells(header), table.rule()]
        for item in rows:
            tree = (components.get(item["name"]) or {}).get("source", {}).get("kind") == "tree"
            plan = item["plan"]
            out.append(table.cells([
                (item["name"], name_width, None),
                ("  " + mark(g, item["installed"]), 4, TONE[item["installed"]]),
                (" " + mark(g, item["active"]), 3, TONE[item["active"]]),
                (version_cell(item, tree, g["arrow"]), 13, None),
                (f"{g['plan'][plan]} {plan}", 9, TONE[plan]),
                (about.get(item["name"], ""), 0, "dim"),
            ]))
        out.append(table.bottom(rounded=False))
    out.append(table.top("Plan"))
    for plan in PLANS:
        found = [item for item in data["items"] if item["plan"] == plan]
        if not found and plan not in ("install", "upgrade"):
            continue
        names = [item["name"] + (f" {item['version_installed']}{g['arrow']}{item['version_pinned']}"
                                 if plan == "upgrade" and item["version_installed"] and item["version_pinned"]
                                 and item["version_installed"] != item["version_pinned"] else "")
                 for item in found] if plan in ("install", "upgrade", "remove") else []
        label = f"{g['plan'][plan]} {plan}".ljust(10) + f"{len(found):>3}  "
        for index, text in enumerate(wrap(names, table.inner - len(label)) or [""]):
            out.append(table.line([(label if index == 0 else " " * len(label), TONE[plan]), (text, None)]))
    names, note = off or ({}, None)
    for harness, title in (("claude", "Claude Code"), ("agy", "agy")):
        label = f"off {title}: "
        for index, text in enumerate(wrap(sorted(names.get(harness, ())), table.inner - len(label))):
            out.append(table.line([(label if index == 0 else " " * len(label), "dim"), (text, None)]))
    for text in textwrap.wrap(note or "", table.inner):
        out.append(table.line([(text, "yellow")]))
    if data["runtime"]["pi"]["status"] == "missing":
        out.append(table.line([("Pi is not found. Install it at the pin first; see INSTALL.md.", "red")]))
    out.append(table.bottom())
    out.append(table.paint(f"{g['yes']} yes  {g['partial']} partial  {g['no']} no  "
                           f"{g['none']} not applicable or unknown", "dim"))
    out.append(table.paint("About: the start of each description. config/catalog.json has the full text and the "
                           "effects of on and off.", "dim"))
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--kit", default=str(ROOT), help="the kit clone (default: the clone of this script)")
    parser.add_argument("--profile", required=True, help="the absolute profile directory; it can be absent")
    parser.add_argument("--name", help="the profile name of the launcher and the alias (default: the directory name)")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print JSON (the default)")
    output.add_argument("--plain", action="store_true", help="print a boxed table")
    parser.add_argument("--with", dest="modules", help="the optional modules of the run, as install.sh --with")
    parser.add_argument("--shell", choices=("bash", "zsh", "none"), help="the shell choice of the run")
    parser.add_argument("--dummies", action="store_true", help="the run turns DUMMIES on")
    parser.add_argument("--claude-plugin", action="store_true", help="the run installs the Claude Code plugin")
    parser.add_argument("--claude-aws", action="store_true", help="the run installs the Claude Code AWS plugins")
    parser.add_argument("--adopt-aws", action="store_true", help="the run moves an AWS entry of the user to the kit pin")
    parser.add_argument("--runtime", help="the runtime of the run: pi or an absolute path, as install.sh --runtime")
    args = parser.parse_args(argv)
    try:
        home = os.environ.get("HOME", "")
        if not os.path.isabs(home):
            raise Refusal("HOME must be set to an absolute path")
        if not os.path.isabs(args.profile):
            raise Refusal("--profile must be an absolute path")
        profile = Path(os.path.normpath(args.profile))
        name = args.name or profile.name
        if not NAME.fullmatch(name):
            raise Refusal("invalid name: use [a-z][a-z0-9-]{0,31}")
        try:
            rows = kit_aws.components(load(Path(args.kit).resolve() / "config/manifest.json"))
        except (Invalid, KeyError, TypeError, AttributeError) as error:
            raise Refusal(f"config/manifest.json: {error}") from None
        modules = modules_of(args.modules, rows) if args.modules is not None else None
        data, catalog, components = inventory(Path(args.kit).resolve(), profile, Path(home), name, dict(os.environ),
                                              modules, args.shell, args.dummies, args.claude_plugin, args.runtime,
                                              args.claude_aws, args.adopt_aws)
    except Refusal as error:
        print(f"kit_inventory: {error}", file=sys.stderr)
        return 2
    if not args.plain:
        print(json.dumps(data, indent=2))
        return 0
    tty = sys.stdout.isatty()
    columns = os.environ.get("COLUMNS", "")
    width = shutil.get_terminal_size((100, 24)).columns if tty else int(columns) if columns.isdigit() else 100
    unicode = (sys.stdout.encoding or "").lower().replace("-", "").startswith("utf")
    color = tty and not os.environ.get("NO_COLOR")
    print(render(data, catalog, components, Path(home), max(72, min(width, 120)), color, UNICODE if unicode else ASCII,
                 edition_off(Path(args.kit).resolve(), kit_skills_off.read(home))))
    return 0


if __name__ == "__main__":
    sys.exit(main())

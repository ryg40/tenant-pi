#!/usr/bin/env python3
"""The Agent Toolkit for AWS rows of install.sh: the pinned clone, the Pi entries and the Claude Code plugins.

Usage: kit_aws.py <action> --kit <root> [--profile <dir>] [--with <modules>] [--claude] [--adopt]

The AWS rows are the components of config/manifest.json with a `git` source. They share one clone of the
upstream repository at the pinned commit, in a folder that the kit owns:
`~/.local/share/tenant-pi/git/<host>/<path of the URL without .git>`.

Actions:
  check   refuse a selection that breaks a `requires` relation of an AWS row; write nothing
  plan    print what a run does for the AWS rows; write nothing, run no git and no claude command
  clone   make the clone or move it to the pin; refuse a link in its path, a clone with local changes, untracked
          files, hidden files or a local git config key that the kit does not write, a clone of another URL, and
          a HEAD that differs from the pin after the checkout
  mcp     manage the kit entry `aws-mcp` in mcp.json and remove old kit entries from mcp-adapter.json
  claude  with the yes only (--claude): the folder marketplace, the plugins of the chosen rows, the kit server
          `aws-mcp` of Claude Code, and the skill link of aws-emulator; turn off the kit parts of the rows that are off
  claude-installed  exit 0 when the Claude Code record of the kit names a part, else 1
The actions claude and claude-installed and the Claude Code plan lines run scripts/kit_aws_claude.py. A kit without
that file (the core edition) refuses the action claude, and claude-installed exits 1.

Ownership: the kit removes or replaces only a part that a kit record names, and only while the part still equals
the record. The profile record kit-aws.json holds each `aws-mcp` entry that the kit wrote, by file name, and the
choice (on or off) of the last run for each row with project links (`chosen`). The record
~/.local/share/tenant-pi/kit-aws-claude.json holds the Claude Code plugins (id and scope), the kit server, the
deniedMcpServers entries and the emulator skill link that the kit made. A part that differs from its record, or that
has no record, is the user's: it stays, with one line, unless --adopt makes it the kit's. A Claude Code plugin in
another scope than the recorded one is the user's too. A Pi skills entry is the kit's when it names a folder of the
kit clone. A Claude Code marketplace is used when its source is the clone folder.

Order of the writes: a record names a new part (as pending) before the kit writes the part, and keeps a part until
its removal is confirmed. So a run that stops halfway leaves no kit part without a record; the next run repairs the
record from the files. The deniedMcpServers entries and the kit server of a Claude Code plugin stay until the
removal of that plugin, or its move to the pin, is confirmed.

Git: each git command runs with the options of GIT_CONFIG and the environment of git_env(): no hook, no fsmonitor,
only the https protocol, no credential helper, no submodule recursion, no automatic gc, no ignore or attributes file
of the user, no system or global git config, no inherited GIT_* variable, no replace objects, and a clone without a
template.
A refusal prints one line on standard error and exits 2. A failed git or claude command exits 1.
"""
import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import configparser  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

# The skills folder of a plugin row; aws-emulator names one skill folder of aws-core instead.
PLUGIN_SKILLS = re.compile(r"plugins/([a-z0-9-]+)/skills")
# The proxy form of the Pi entry of the pinned repository: uvx mcp-proxy-for-aws-cli==<version>.
PROXY = re.compile(r"mcp-proxy-for-aws-cli==\d+\.\d+\.\d+")
SERVER = "aws-mcp"
KIT_DESCRIPTION = "AWS MCP Server of the Agent Toolkit for AWS: AWS documentation, Regions and AWS API calls (tenant-pi kit entry)"
UV_LINE = "aws-core: no uvx on PATH; the aws-mcp server starts with uvx. Install uv: https://docs.astral.sh/uv/"
# The kit launcher of the proxy: unsigned unless AWS_MCP_PROXY_PROFILES names a profile (kit_aws_proxy.py).
LAUNCHER = Path(__file__).resolve().parent / "kit_aws_proxy.py"
KIT_DATA = ".local/share/tenant-pi"
PROFILE_RECORD = "kit-aws.json"
# The options of each git command of the installer. A hook path of os.devnull runs no hook.
# The ignore and attributes files of the user do not apply either: the clean check sees each untracked file.
GIT_CONFIG = ("core.hooksPath=" + os.devnull, "core.fsmonitor=false", "protocol.allow=never", "protocol.https.allow=always",
              "credential.helper=", "submodule.recurse=false", "fetch.recurseSubmodules=false", "gc.auto=0",
              "maintenance.auto=false", "core.excludesFile=" + os.devnull, "core.attributesFile=" + os.devnull)
# The keys of the local git config that `git clone` writes. Another key (a hook path, a filter, an include, a
# work tree) can run code or move the checkout, so the kit refuses the clone.
LOCAL_KEYS = re.compile(r"core\.(repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode"
                        r"|symlinks)|remote\.origin\.(url|fetch)|branch\.\S+\.(remote|merge)")
# The trees of the clone that agents read: the plugins and the marketplace file. An ignored file there refuses the
# clone, except the caches that Python and Finder write.
EXPOSED = ("plugins", ".claude-plugin")
# put() without an expected content: replace the file whatever it holds.
ANY = object()


class Refusal(Exception):
    """One line for standard error; exit 2."""


class Changed(Exception):
    """The file changed after the kit read it; the kit did not write it."""


def read_record(path):
    """A kit record: a JSON object, or {} when the file is absent."""
    path = Path(path)
    if path.is_symlink():
        raise Refusal(f"refusing a symlink {path}")
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        raise Refusal(f"{path} is not valid JSON; move it away and run again") from None
    if not isinstance(data, dict):
        raise Refusal(f"{path} is not a JSON object; move it away and run again")
    return data


def write_record(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise Refusal(f"refusing a symlink {path}")
    put(path, data)


def components(manifest):
    """The AWS rows: the components with a git source, in manifest order."""
    return {cid: one for cid, one in manifest["components"].items() if one["source"]["kind"] == "git"}


def source(rows):
    """The one git source of the rows; validate.py refuses two commits for one URL."""
    found = {(one["source"]["url"], one["source"]["commit"]) for one in rows.values()}
    if len(found) != 1:
        raise Refusal("the AWS rows must name one git URL and one commit")
    url, commit = found.pop()
    return url, commit


def clone_root(home):
    """The kit-owned root of the clones."""
    return Path(home) / KIT_DATA / "git"


def clone_dir(home, url):
    host, _, path = url.removeprefix("https://").partition("/")
    return clone_root(home) / host / path.removesuffix(".git")


def plugin_of(component):
    """The plugin name of a plugin row, else None (aws-emulator)."""
    skills = component["resources"]["skills"]
    found = PLUGIN_SKILLS.fullmatch(skills[0]) if len(skills) == 1 else None
    return found.group(1) if found else None


def selection(text, rows):
    names = [] if text in (None, "", "none") else text.split(",")
    return [one for one in names if one in rows]


def check(rows, selected):
    for cid in selected:
        for need in rows[cid]["requires"]:
            if need in rows and need not in selected:
                raise Refusal(f"{cid} needs {need}; add {need} to the modules")


# ---------------------------------------------------------------------------
# The clone. The inventory reads it without git.
# ---------------------------------------------------------------------------

def head_of(clone):
    """The commit of HEAD from the files of the clone, or None. No git command runs."""
    git = Path(clone) / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
    except OSError:
        return None
    if re.fullmatch(r"[0-9a-f]{40}", head):
        return head
    ref = head.removeprefix("ref: ").strip()
    try:
        return (git / ref).read_text().strip()
    except OSError:
        pass
    try:
        for line in (git / "packed-refs").read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref:
                return parts[0]
    except OSError:
        pass
    return None


def origin_of(clone):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        parser.read(Path(clone) / ".git/config")
        return parser.get('remote "origin"', "url", fallback=None)
    except (configparser.Error, OSError):
        return None


def linked_part(home, clone):
    """The first symlink from the kit-owned root down to the clone and its .git, else None."""
    root = clone_root(home)
    parts = Path(clone).relative_to(root).parts
    paths = [root] + [root.joinpath(*parts[:index]) for index in range(1, len(parts) + 1)] + [Path(clone) / ".git"]
    return next((path for path in paths if path.is_symlink()), None)


def confined(home, clone):
    """True when the resolved clone path is the clone path below the resolved kit-owned root."""
    root = clone_root(home)
    return Path(clone).resolve() == root.resolve() / Path(clone).relative_to(root)


def clone_state(clone, url, commit, home=None):
    """absent, pinned, moved (another commit of the same URL), linked (a link in its path) or foreign."""
    clone = Path(clone)
    if home is not None and (linked_part(home, clone) is not None or not confined(home, clone)):
        return "linked"
    if not clone.exists() and not clone.is_symlink():
        return "absent"
    if clone.is_symlink() or not (clone / ".git").is_dir() or origin_of(clone) != url:
        return "foreign"
    return "pinned" if head_of(clone) == commit else "moved"


def git_env(env=None):
    """The environment of the git commands: no inherited GIT_* variable or SSH_ASKPASS, no system or global
    config, no terminal prompt, no replace objects, no system attributes."""
    found = {key: value for key, value in (os.environ if env is None else env).items()
             if not key.startswith("GIT_") and key != "SSH_ASKPASS"}
    found.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                 GIT_NO_REPLACE_OBJECTS="1", GIT_ATTR_NOSYSTEM="1")
    return found


def git_command(*args):
    return ["git", *[part for one in GIT_CONFIG for part in ("-c", one)], *args]


def git(run, *args, cwd=None, check=True):
    done = run(git_command(*args), cwd=cwd, capture_output=True, text=True, env=git_env())
    if check and done.returncode:
        name = next((one for one in args if not one.startswith("-") and not os.path.isabs(one)), args[0])
        raise RuntimeError("git " + name + " exited " + str(done.returncode) + ": " + (done.stderr or "").strip()[:300])
    return done if not check else done.stdout.strip()


def tolerated(path):
    """An ignored file that the clean check accepts: a Python bytecode cache or a Finder file."""
    parts = path.split("/")
    return "__pycache__" in parts or parts[-1] == ".DS_Store"


def check_clean(run, clone, action):
    """Refuse a clone that differs from its HEAD: a local git config key that the kit does not write, a tracked
    change, an untracked file, a file that git hides from status, or an ignored file in EXPOSED."""
    where = str(clone)
    keys = [one for one in git(run, "-C", where, "config", "--local", "--name-only", "--list").splitlines() if one]
    bad = [one for one in keys if not LOCAL_KEYS.fullmatch(one)]
    if bad:
        raise Refusal(f"{clone}: the local git config has {bad[0]}, which the kit does not write; the kit does not {action} it")
    changes = git(run, "--no-optional-locks", "-C", where, "status", "--porcelain", "--untracked-files=all",
                  "--ignore-submodules=none")
    if changes:
        raise Refusal(f"{clone} has local changes or untracked files ({changes.splitlines()[0].strip()});"
                      f" the kit does not {action} it")
    hidden = [one for one in git(run, "-C", where, "ls-files", "-v").splitlines() if one and not one.startswith("H ")]
    if hidden:
        raise Refusal(f"{clone} has a file that git hides from status ({hidden[0]}); the kit does not {action} it")
    ignored = [one for one in git(run, "-C", where, "ls-files", "-z", "--others", "--ignored", "--exclude-standard",
                                  "--", *EXPOSED).split("\0") if one and not tolerated(one)]
    if ignored:
        raise Refusal(f"{clone} has an ignored file in a tree that agents read ({ignored[0]}); the kit does not {action} it")


def ensure_clone(home, url, commit, run=subprocess.run):
    """Make the clone at the pin, or move it there. Returns a line for the report."""
    root = clone_root(home)
    clone = clone_dir(home, url)

    def confine():
        link = linked_part(home, clone)
        if link is not None:
            raise Refusal(f"{link} is a symlink; the kit clone and each folder from {root} down to it must be plain folders")
        if not confined(home, clone):
            raise Refusal(f"{clone} resolves outside {root}; the kit refuses it")

    confine()
    state = clone_state(clone, url, commit)
    if state == "foreign":
        raise Refusal(f"{clone} exists and is not a clone of {url}; move it away and run again")
    if state == "pinned":
        check_clean(run, clone, "change")
        verify(run, clone, commit)
        return f"aws: clone {clone} is at the pin {commit[:7]}"
    if state == "moved":
        check_clean(run, clone, "move")
        fetch(run, clone, commit)
        git(run, "-C", str(clone), "checkout", "--quiet", "--detach", commit)
        verify(run, clone, commit)
        check_clean(run, clone, "use")
        return f"aws: clone {clone} moved to the pin {commit[:7]}"
    clone.parent.mkdir(parents=True, exist_ok=True)
    confine()
    work = Path(tempfile.mkdtemp(prefix="." + clone.name + "-", dir=clone.parent))
    try:
        git(run, "clone", "--quiet", "--template=", "--no-checkout", url, str(work / "clone"))
        fetch(run, work / "clone", commit)
        git(run, "-C", str(work / "clone"), "checkout", "--quiet", "--detach", commit)
        verify(run, work / "clone", commit)
        check_clean(run, work / "clone", "use")
        os.rename(work / "clone", clone)
    finally:
        # Only the folder that this call made; a moved clone has left it.
        shutil.rmtree(work, ignore_errors=True)
    return f"aws: cloned {url} at the pin {commit[:7]} into {clone}"


def fetch(run, clone, commit):
    if git(run, "-C", str(clone), "cat-file", "-e", commit + "^{commit}", check=False).returncode:
        git(run, "-C", str(clone), "fetch", "--quiet", "origin", commit)


def verify(run, clone, commit):
    head = git(run, "-C", str(clone), "rev-parse", "HEAD")
    if head != commit:
        raise Refusal(f"{clone}: HEAD is {head[:12]}, not the pin {commit[:12]}; the kit refuses it")


# ---------------------------------------------------------------------------
# Pi: the skills entries of settings.json and the aws-mcp entry.
# ---------------------------------------------------------------------------

def expected_skills(clone, component):
    return [str(Path(clone) / item) for item in component["resources"]["skills"]]


def user_skills(entries, clone, component):
    """Skills entries of the user for the same folders of another clone: kept unless the user adopts them."""
    tails = ["/" + item for item in component["resources"]["skills"]]
    own = set(expected_skills(clone, component))
    return [one for one in entries if isinstance(one, str) and one not in own and one[:1] not in ("!", "+", "-")
            and any(one.rstrip("/").endswith(tail) for tail in tails)]


def skill_folders(clone, component):
    """The skill folders of a row in the clone: the folder itself when it holds SKILL.md, else its subfolders that do."""
    found = []
    for one in expected_skills(clone, component):
        path = Path(one)
        if (path / "SKILL.md").is_file():
            found.append(path)
        elif path.is_dir():
            found += sorted(sub for sub in path.iterdir() if (sub / "SKILL.md").is_file())
    return found


def project_links(profile, folders):
    """{project: the skill folders that a symbolic link in <profile>/projects-memory/<project>/skills reaches}.

    The hermes extension loads such a store only in its repository, so these links scope the skills of a row."""
    found = {}
    real = [(folder, folder.resolve()) for folder in folders]
    for store in sorted((Path(profile) / "projects-memory").glob("*/skills")):
        try:
            links = [one for one in sorted(store.iterdir()) if one.is_symlink()]
        except OSError:
            continue
        for link in links:
            try:
                target = link.resolve()
            except (OSError, RuntimeError):
                # A link loop does not count.
                continue
            for folder, path in real:
                # Only a link to the skill folder itself counts: not a file in it, not a missing sub-path.
                if target == path and path.is_dir():
                    found.setdefault(store.parent.name, set()).add(folder)
    return found


def chosen_rows(profile):
    """{row: on} of the record: the choice of the last run for each AWS row with project links."""
    found = read_record(Path(profile) / PROFILE_RECORD).get("chosen")
    return {cid: on for cid, on in found.items() if isinstance(on, bool)} if isinstance(found, dict) else {}


def record_choice(profile, clone, rows, modules):
    """Record on or off for each AWS row whose skill folders have project links.

    The kit does not make or remove those links, so they cannot show an off: the inventory reads this record."""
    path = Path(profile) / PROFILE_RECORD
    chosen = chosen_rows(profile)
    for cid, component in rows.items():
        if project_links(profile, skill_folders(clone, component)):
            chosen[cid] = cid in modules
    record = read_record(path)
    if chosen and chosen != record.get("chosen"):
        record["chosen"] = chosen
        write_record(path, record)


def pi_skills(settings, clone, rows, selected, adopt, profile):
    """Change settings['skills'] for the selection; return the report lines. Only the kit entries are removed.

    A selected row whose skill folders have links in the hermes project stores of the profile stays project-scoped:
    the kit adds no global entry for it and removes its own entry."""
    entries = settings.get("skills")
    if entries is not None and not isinstance(entries, list):
        # The kit wrote no entry into a value that is not a list; only a selected row needs the list.
        if selected:
            raise Refusal("settings skills must be a list")
        return []
    entries = list(entries or [])
    lines = []
    for cid, component in rows.items():
        wanted = expected_skills(clone, component)
        if cid in selected:
            folders = skill_folders(clone, component)
            linked = project_links(profile, folders)
            if linked:
                for one in wanted:
                    if one in entries:
                        entries[:] = [entry for entry in entries if entry != one]
                        lines.append(f"{cid}: project scope: removes the skills entry {one}")
                lines.append(f"kept: {cid}: project scope: the skills load only in {', '.join(sorted(linked))}"
                             f" (links in {Path(profile) / 'projects-memory'}/<project>/skills); no global entry")
                for project in sorted(linked):
                    missing = [one.name for one in folders if one not in linked[project]]
                    if missing:
                        lines.append(f"{cid}: project {project} has no link for {', '.join(missing)}; add one in"
                                     f" {Path(profile) / 'projects-memory' / project / 'skills'}")
                continue
            theirs = user_skills(entries, clone, component)
            if theirs and not adopt:
                lines += [f"kept: {cid}: your skills entry {one}; --adopt-aws moves it to the kit clone" for one in theirs]
                continue
            for one in theirs:
                entries.remove(one)
                lines.append(f"{cid}: adopts the skills entry {one}")
            for one in wanted:
                if one not in entries:
                    entries.append(one)
                    lines.append(f"{cid}: skills entry {one}")
        else:
            for one in wanted:
                if one in entries:
                    entries[:] = [entry for entry in entries if entry != one]
                    lines.append(f"{cid}: off: removes the skills entry {one}")
    if entries or "skills" in settings:
        settings["skills"] = entries
    return lines


def upstream_entry(clone):
    """The aws-mcp entry of the pinned repository for agents other than Claude Code (plugins/aws-core/mcp.json)."""
    path = Path(clone) / "plugins/aws-core/mcp.json"
    try:
        entry = json.loads(path.read_text())["mcpServers"][SERVER]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refusal(f"{path} has no {SERVER} entry") from None
    args = entry.get("args") if isinstance(entry, dict) else None
    if entry.get("command") != "uvx" or not isinstance(args, list) or not args or not all(
            isinstance(one, str) for one in args) or not PROXY.fullmatch(args[0]):
        raise Refusal(f"{path}: the {SERVER} entry is not the form uvx mcp-proxy-for-aws-cli==<version>")
    return entry


def kit_entry(clone):
    """The kit entry: the kit launcher with the arguments of the pinned entry (kit_aws_proxy.py). The native entry has
    codemode exposure, as each entry of scripts/mcp_to_native.py: scripts can call its tools, the prompt lists none."""
    entry = upstream_entry(clone)
    return {"command": "python3", "args": [str(LAUNCHER), *entry["args"]], "description": KIT_DESCRIPTION,
            "exposure": "codemode"}


def mcp_files(profile):
    return Path(profile) / "mcp.json", Path(profile) / "mcp-adapter.json"


def mcp_records(profile):
    """(recorded, pending) of the profile record: {file name: entry} of the aws-mcp entries that the kit wrote, and
    {file name: entry} of the entries that a run was about to write (the record names them before the file)."""
    data = read_record(Path(profile) / PROFILE_RECORD)
    return tuple(data.get(key) if isinstance(data.get(key), dict) else {} for key in ("mcp", "pending"))


def recorded_mcp(profile):
    """{file name: entry} of the aws-mcp entries that the kit wrote into the MCP files of the profile."""
    return mcp_records(profile)[0]


def mcp_owned(record, path, entry):
    """True when the entry is the one that the kit wrote into this file: it equals the record."""
    return entry is not None and record.get(Path(path).name) == entry


def read_servers(path):
    if path.is_symlink():
        raise Refusal("refusing a symlink " + path.name)
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
    except ValueError:
        raise Refusal(path.name + " is not valid JSON") from None
    servers = data.setdefault("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise Refusal(path.name + " has no mcpServers object")
    return data, servers


def mcp_plan(profile, clone, modules, adopt, commit=None):
    """[(path, action, entry, report line)] of the aws-mcp step, without a write. action: write, remove, record
    (the entry stays and the record takes it) or None.

    With `commit`, a clone at another commit gives no entry: the run reads the entry after the clone step."""
    files = mcp_files(profile)
    record, pending = mcp_records(profile)
    steps = []
    for path in files:
        wanted = "aws-core" in modules and path.name == "mcp.json"
        if not wanted and not path.is_file():
            continue
        try:
            _, servers = read_servers(path)
        except (Refusal, OSError):
            if wanted:
                raise
            # A file that the kit cannot read holds no entry that the kit can take out.
            continue
        old = servers.get(SERVER)
        mine = mcp_owned(record, path, old) or mcp_owned(pending, path, old)
        if wanted:
            if not (Path(clone) / "plugins/aws-core/mcp.json").is_file() or commit and head_of(clone) != commit:
                steps.append((path, None, None, f"aws-core: MCP entry {SERVER} in {path}, from the pinned clone"))
                continue
            entry = kit_entry(clone)
            if old == entry and mine:
                steps.append((path, None, None, f"aws-core: MCP entry {SERVER} unchanged"))
            elif old is None or mine:
                steps.append((path, "write", entry, f"aws-core: MCP entry {SERVER} in {path} ({entry['args'][1]})"))
            elif not adopt:
                steps.append((path, None, None, f"kept: {path} has your own {SERVER} entry; --adopt-aws replaces it"
                                                " with the kit entry"))
            elif old == entry:
                steps.append((path, "record", entry, f"aws-core: adopts your {SERVER} entry in {path}"))
            else:
                steps.append((path, "write", entry, f"aws-core: adopts and replaces your {SERVER} entry in {path}"))
        elif mine:
            steps.append((path, "remove", None, f"aws-core: off: removes the kit entry {SERVER} from {path}"))
        elif old is not None and path.name in record:
            steps.append((path, None, None, f"kept: the {SERVER} entry in {path} changed after the kit wrote it;"
                                            " it is yours now and stays"))
    return steps


def backup(path):
    fd, name = tempfile.mkstemp(prefix=path.name + ".backup-", dir=path.parent)
    os.close(fd)
    shutil.copy2(path, name)
    print("backup: " + name)


def content(path):
    """The bytes of a file, or None when it is absent."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def json_indent(raw):
    """The indent of a JSON file: a tab or a number of spaces; 2 for a file with no indented line."""
    found = re.search(rb"\n([ \t]+)\S", raw or b"")
    if not found:
        return 2
    space = found.group(1).decode()
    return "\t" if space.startswith("\t") else len(space)


def put(path, data, expect=ANY, indent=2):
    """Replace the file with the JSON of `data`. With `expect` (the bytes of the read, None for no file), the replace
    happens only while the file still holds them; else Changed and no write."""
    fd, name = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    with os.fdopen(fd, "w") as stream:
        stream.write(json.dumps(data, indent=indent) + "\n")
    os.chmod(name, 0o600)
    if expect is not ANY and content(path) != expect:
        os.unlink(name)
        raise Changed(str(path))
    os.replace(name, path)


def mcp_apply(profile, clone, modules, adopt):
    """The aws-mcp step. The record names a new entry as pending before its file holds it, and keeps a removed entry
    until its file no longer holds it. A run that stops halfway leaves no kit entry without a record."""
    profile = Path(profile)
    record_path = profile / PROFILE_RECORD
    record = read_record(record_path)
    owned, pending = (dict(one) for one in mcp_records(profile))
    saved = [json.dumps([owned, pending], sort_keys=True)]

    def save():
        text = json.dumps([owned, pending], sort_keys=True)
        if text != saved[0]:
            record["mcp"] = owned
            if pending:
                record["pending"] = pending
            else:
                record.pop("pending", None)
            write_record(record_path, record)
            saved[0] = text

    for path, action, entry, line in mcp_plan(profile, clone, modules, adopt):
        print(line)
        if action == "record":
            owned[path.name] = entry
            save()
        if action not in ("write", "remove"):
            continue
        data, servers = read_servers(path)
        if action == "write":
            pending[path.name] = entry
            save()
        if path.exists():
            backup(path)
        if action == "remove":
            del servers[SERVER]
        else:
            servers[SERVER] = entry
        put(path, data)
        if action == "remove":
            owned.pop(path.name, None)
        else:
            owned[path.name] = pending.pop(path.name)
        save()
    # The record follows the files: a pending entry that its file holds is the kit's, and a recorded entry that its
    # file no longer holds as the kit wrote it is the user's now.
    for name in sorted(set(owned) | set(pending)):
        path = profile / name
        try:
            current = read_servers(path)[1].get(SERVER) if path.is_file() else None
        except (Refusal, OSError):
            current = None
        if name in pending and pending.pop(name) == current:
            owned[name] = current
        if name in owned and owned[name] != current:
            del owned[name]
    save()
    if "aws-core" in modules and not shutil.which("uvx"):
        print(UV_LINE)


# ---------------------------------------------------------------------------
# Claude Code: the folder marketplace and the plugins, only after the yes (scripts/kit_aws_claude.py).
# ---------------------------------------------------------------------------

def claude_part():
    """The Claude Code part of the AWS rows, or None when the kit has no scripts/kit_aws_claude.py (the core edition).
    The file check comes first: scripts is a namespace package, so the import alone can find the file of another
    checkout in the current folder."""
    if not (Path(__file__).resolve().parent / "kit_aws_claude.py").is_file():
        return None
    try:
        from scripts import kit_aws_claude
    except ImportError:
        return None
    return kit_aws_claude


# ---------------------------------------------------------------------------
# The plan.
# ---------------------------------------------------------------------------

def plan_lines(home, profile, rows, modules, claude, adopt, skills=True):
    url, commit = source(rows)
    clone = clone_dir(home, url)
    selected = selection(",".join(modules), rows)
    lines = []
    state = clone_state(clone, url, commit, home)
    if selected:
        text = {"absent": "absent; the run clones it", "pinned": "at the pin; the run checks that it is clean",
                "moved": f"at {str(head_of(clone))[:7]}; the run moves it to the pin",
                "linked": "a link in its path; the run refuses it",
                "foreign": "not a clone of this URL; the run refuses it"}[state]
        lines.append(f"aws: clone {url} at {commit[:7]} in {clone} ({text})")
        if not shutil.which("git"):
            raise Refusal("the AWS rows need git on PATH")
    settings_path = Path(profile) / "settings.json"
    try:
        settings = json.loads(settings_path.read_text()) if settings_path.is_file() else {}
    except ValueError:
        raise Refusal(f"{settings_path} is not valid JSON") from None
    if skills:
        lines += pi_skills(settings if isinstance(settings, dict) else {}, clone, rows, selected, adopt,
                           profile)
    lines += [line for _, _, _, line in mcp_plan(profile, clone, modules, adopt, commit)]
    if "aws-core" in selected and not shutil.which("uvx"):
        lines.append(UV_LINE)
    part = claude_part()
    if part:
        lines += part.plan_lines(home, rows, selected, claude)
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("action", choices=("check", "plan", "clone", "mcp", "claude", "claude-installed"))
    parser.add_argument("--kit", required=True)
    parser.add_argument("--profile")
    parser.add_argument("--with", dest="modules", default="none")
    parser.add_argument("--claude", action="store_true", help="the yes to the Claude Code AWS plugins")
    parser.add_argument("--adopt", action="store_true", help="move an AWS entry of the user to the kit pin")
    args = parser.parse_args(argv)
    try:
        home = os.environ.get("HOME", "")
        if not os.path.isabs(home):
            raise Refusal("HOME must be set to an absolute path")
        manifest = json.loads((Path(args.kit) / "config/manifest.json").read_text())
        rows = components(manifest)
        modules = [] if args.modules in ("", "none") else args.modules.split(",")
        selected = selection(args.modules, rows)
        url, commit = source(rows)
        clone = clone_dir(home, url)
        if args.action == "check":
            check(rows, selected)
        elif args.action == "plan":
            for line in plan_lines(home, args.profile, rows, modules, args.claude, args.adopt):
                print(line)
        elif args.action == "clone":
            print(ensure_clone(home, url, commit))
        elif args.action == "mcp":
            # The choice first: a refusal of the aws-mcp step does not undo the choice of the user.
            record_choice(Path(args.profile), clone, rows, modules)
            mcp_apply(Path(args.profile), clone, modules, args.adopt)
        elif args.action == "claude":
            if not args.claude:
                raise Refusal("the claude action needs the yes (--claude)")
            part = claude_part()
            if not part:
                raise Refusal("this kit has no Claude Code part (scripts/kit_aws_claude.py; the core edition)")
            return 0 if part.claude_apply(home, clone, rows, selected, commit, args.adopt) else 1
        elif args.action == "claude-installed":
            part = claude_part()
            return 0 if part and part.claude_installed(home) else 1
    except Refusal as error:
        print("kit_aws: " + str(error), file=sys.stderr)
        return 2
    except (RuntimeError, OSError) as error:
        print("kit_aws: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # Run the module as scripts.kit_aws, the copy that scripts/kit_aws_claude.py imports: both then share one Refusal.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import kit_aws
    sys.exit(kit_aws.main())

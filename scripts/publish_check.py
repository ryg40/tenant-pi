#!/usr/bin/env python3
"""Check the explicit and directory-rule publish set; never traverse private inputs."""
import argparse
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from validate import ROOT, TREE_COMPONENTS, Invalid, load, manifest, fail, tree_items
from examples import render

# Required paths outside the script, test and documentation directory rules.
PUBLISH = (
    ".github/workflows/checks.yml",
    ".gitignore",
    ".env.example",
    "README.md",
    "LICENSE",
    "SECURITY.md",
    "packages/openviking-pi/LICENSE",
    "packages/tenantext/extensions/doctor/wiki.ts",
    "packages/tenantext/test/doctor-wiki.test.ts",
    "INSTALL.md",
    "POST_INSTALL.md",
    "UPDATE.md",
    "install.sh",
    "config/manifest.json",
    "config/catalog.json",
    "config/settings.example.json",
    "config/models.example.json",
    "extensions/peer-override-reminder.ts",
    "skills/tenant-pi-install/SKILL.md",
    "config/memory-candidates.example.md",
    ".gitleaks.toml",
    "AGENTS.md",
    "GLOSSARY.md",
)
# Exact local artifacts, never part of the portable inventory or a tracked source tree. The pages are
# built on demand with `scripts/architecture_build.py`.
LOCAL_FILES = ("docs/architecture-local.html", "docs/architecture/local-values.json", "docs/architecture.html")
# Exact local paths that Claude Code writes when it loads the plugin from a checkout (`claude --plugin-dir`). The same
# rules as for LOCAL_FILES; a path that ends in "/" stands for each file of that folder.
PLUGIN_LOCAL = ("packages/tenantext/claude-code/tsconfig.json", "packages/tenantext/claude-code/.claude-plugin/types/")
# Local SvelteKit build output directories of the Servr and Walkr app pages; never tracked or published.
APP_BUILD_LOCAL = ("packages/servr/app/build/", "packages/servr/app/.svelte-kit/",
                   "packages/walkr/app/build/", "packages/walkr/app/.svelte-kit/")

# Directory rules: (directory, technical excludes relative to that directory).
# Private-copy exclusions belong in the optional list, not in published source text.
PUBLISH_DIRS = (
    ("scripts", ()),
    ("tests", ()),
    ("docs", tuple(name.removeprefix("docs/") for name in LOCAL_FILES if name.startswith("docs/"))),
    ("packages/tenantext", ("node_modules/", "extensions/doctor/wiki.ts", "test/doctor-wiki.test.ts")),
    # A vendored copy. Its `shared/` directory is committed source, not build output.
    ("packages/openviking-pi", ("node_modules/", "LICENSE")),
    ("packages/agentcore-pi", ("node_modules/",)),
    ("packages/agentcore-memory-core", ("node_modules/",)),
    ("packages/agentcore-claude", ("node_modules/",)),
    ("packages/agentcore-memory-admin", ("node_modules/",)),
    # The memory chain in shadow: a Pi extension file and a Claude Code plugin.
    ("packages/memory-chain", ("node_modules/",)),
    ("packages/okknow", ()),
    ("packages/servr", ("app/node_modules/", "app/build/", "app/.svelte-kit/")),
    ("packages/heliumpublic", ()),
    # The confluence skill and its wrapper; the kit ships no code of confluence-cli.
    ("packages/confluence", ()),
    # The files of the agy component (full edition); this row publishes nothing when the folder is absent (core).
    ("packages/agy", ()),
    # The codemode MCP server of agy (full edition); this row publishes nothing when the folder is absent (core).
    ("packages/agy-codemode", ("node_modules/",)),
    # The Walkr package. Its hosted deployment and upstream design files are in the private-copy list.
    ("packages/walkr", ("node_modules/", "app/node_modules/", "app/build/", "app/.svelte-kit/")),
    # The memory viewer of the local server.
    ("packages/memory", ("node_modules/",)),
    # Team agent mail: the CLI and tracker adapter, its skill, the Pi extension, the Claude Code plugin with the check
    # hooks and the agy rule.
    ("packages/agent-mail", ()),
)
# Optional list of repository-relative files or directory prefixes ending in "/".
# The list excludes itself. A portable copy has neither the list nor its excluded files.
DEV_ONLY_REL = "scripts/dev-only-files.txt"
EDITIONS = ("full", "core")
EDITION_LIST_REL = {"core": "scripts/editions/core.txt"}
EDITION_ALLOW_REL = {"core": "scripts/editions/core-allow.txt"}
PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----"),
    re.compile(r"(?i)(?:api[_-]?key|bearer|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_./+-]{20,}"),
)
# Reviewed lines that match PATTERNS but hold no secret: (path, exact line text without the
# line end). A match is dropped only when the line of that file is exactly this text.
# The exception is the exact line text, not a line number: each copy of the text in that
# file is dropped. Add an entry only after review; a changed line is a new finding.
# This file is in the publish set too, so each text is split where PATTERNS would match.
PATTERN_ALLOW = (
    # A reference to the environment variable name, not a value (Tenantext codex-accounts).
    ("packages/tenantext/extensions/codex-accounts/routing.ts",
     '\t\treturn { baseUrl: url.toString().replace(/\\/$/, ""), apiKey: '
     'env.TENANTEXT_LITELLM_API_KEY ? "$TENANTEXT_LITELLM_API_KEY" : undefined };'),
    # A canary fixture of the Tenantext tracker publish test, not a token.
    ("packages/tenantext/tracker/tests/test_publish.py", 'BEARER = ' '"CANARY-BEARER-TOKEN-51d0"'),
    # A property that says whether a key is set, and a variable name; no value (vendored OpenViking extension).
    ("packages/openviking-pi/shared/credentials.mjs", '    hasApiKey: ' 'connection.hasApiKey,'),
    ("packages/openviking-pi/shared/plugin-config.mjs", '    hasApiKey: ' 'connection.hasApiKey,'),
    ("packages/openviking-pi/tests/config.test.mjs", '    OPENVIKING_API_KEY: ' 'process.env.OPENVIKING_API_KEY,'),
    # The source label and the masked display property, not credentials (generated doctor).
    ("packages/openviking-pi/shared/doctor-core.mjs",
     '    apiKey = ' 'env.OPENVIKING_BEARER_TOKEN ? "env OPENVIKING_BEARER_TOKEN" : "env OPENVIKING_API_KEY";'),
    ("packages/openviking-pi/shared/doctor-core.mjs", '        apiKey: ' 'configInfo.keyInfo.display,'),
)

# Public reader rules: content that a reader of your published copy must not get
# (docs/publishing.md, "Public reader rules"). One (rule name, regular expression) pair for
# each class that a pattern can find. This file is in the publish set too, so each
# expression is written in a form that does not match its own source text, and no comment
# of this file gives an example of a match.
PUBLIC_RULES = (
    # A reference to an entry of a private tracker: the word for an issue or a ticket, then a
    # number; a planning map with a number; a decision with a letter code; a repository name,
    # with an optional owner part, then a hash sign and a number. The repository name has no
    # dot, and no word character, dot, colon, slash or hyphen comes before it, so that a file
    # anchor, an id with a prefix and a URL fragment stay clean.
    ("tracker-reference", re.compile(
        r"(?i)\b(?:(?:issue|ticket)s?[ \t]+#?[0-9]+|map[ \t]+[0-9]{1,3}\b(?![.,]?[0-9])|decision[ \t]+[A-Z][0-9]+)\b"
        r"|(?<![\w.:/-])(?:[A-Z][\w.-]*/)?[A-Z][\w-]+#[0-9]+\b")),
    # A path of the home directory of the administrator or of a stack layout of one host.
    ("machine-path", re.compile(r"(?<![A-Za-z0-9_.~-])/(?:root|opt/" r"stacks)(?:/|\b)")),
    # A record of work on one host: the phrase for the one reference machine; a record word and a
    # date in one line; a date and a phrase for one host in one line, in each order.
    ("host-record", re.compile(
        r"(?i)\b(?:reference[ \t]+host\b"
        r"|(?:observ(?:ed|ation)|verified|seen|decision|decided|approved|accepted)\b[^\n]{0,60}?\b20[0-9]{2}-[0-9]{2}-[0-9]{2}\b"
        r"|20[0-9]{2}-[0-9]{2}-[0-9]{2}\b[^\n]{0,80}?\b(?:this|live|lab|test)[ \t]+(?:host|vm)\b"
        r"|(?:this|live|lab|test)[ \t]+(?:host|vm)\b[^\n]{0,80}?\b20[0-9]{2}-[0-9]{2}-[0-9]{2}\b)")),
)
# Path prefixes that the public reader rules do not check yet. The whole publish set is
# checked when this tuple is empty. `--public` always reports on the whole publish set.
PUBLIC_PENDING = ()
# The lists of scripts/scan.sh (docs/secret-handling.md), relative to the repository root.
DENY_REL, LOCAL_DENY_REL = "scripts/host-values.deny", ".local/host-values.deny"
ALLOW_REL, ALLOW_LINES_REL = "scripts/host-values.allow", "scripts/host-values.allow-lines"


def _list_lines(path):
    """The entries of one list file: stripped lines, without comments and empty lines."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def local_deny_file(root=ROOT):
    """The path of the local deny list, as scripts/scan.sh finds it, or None.

    `SCAN_LOCAL_DENY` names the file. Else it is `.local/host-values.deny` of the checkout,
    or of the main checkout for a linked worktree. A clone of the portable mirror has none.
    """
    named = os.environ.get("SCAN_LOCAL_DENY")
    if named:
        return Path(named) if Path(named).is_file() else None
    own = Path(root) / LOCAL_DENY_REL
    if own.is_file():
        return own
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=root, text=True, capture_output=True)
    if common.returncode == 0 and common.stdout.strip():
        git_dir = (Path(root) / common.stdout.strip()).resolve()
        if git_dir.name == ".git" and (git_dir.parent / LOCAL_DENY_REL).is_file():
            return git_dir.parent / LOCAL_DENY_REL
    return None


def deny_rules(root=ROOT):
    """(rule id, literal pattern) for each line of the tracked and of the local deny list.

    The rule ids are the ids of scripts/scan.sh: `host-value-<n>` and `host-value-local-<n>`.
    """
    rules = [(f"host-value-{n}", pattern) for n, pattern in enumerate(_list_lines(Path(root) / DENY_REL), 1)]
    local = local_deny_file(root)
    if local is not None:
        rules += [(f"host-value-local-{n}", pattern) for n, pattern in enumerate(_list_lines(local), 1)]
    return rules


def accepted_lines(root=ROOT):
    """The (path, sha256 of the exact line text) pairs of scripts/host-values.allow-lines."""
    pairs = set()
    for line in _list_lines(Path(root) / ALLOW_LINES_REL):
        path, _, digest = line.partition("\t")
        pairs.add((path, digest))
    return pairs


def public_findings(names, root=ROOT, deny=None, allow=None, accepted=None):
    """Sorted (path, line number, rule id) for each public reader finding in the files `names`.

    A finding is a match of `PUBLIC_RULES`, or a deny-list pattern (a literal, any case). As in
    scripts/scan.sh: a deny-list pattern that is only inside an exact URL of the allow list is
    dropped, a deny list is not searched for its own patterns, and a line whose path and hash
    are in the accepted lines gives no finding. A finding never holds text of the file.
    """
    deny = deny_rules(root) if deny is None else deny
    allow = _list_lines(Path(root) / ALLOW_REL) if allow is None else allow
    accepted = accepted_lines(root) if accepted is None else accepted
    lowered = [(rule, pattern.lower()) for rule, pattern in deny]
    found = []
    for name in names:
        text = (Path(root) / name).read_bytes().decode("utf-8", "replace")
        for number, line in enumerate(text.split("\n"), 1):
            rules = [rule for rule, pattern in PUBLIC_RULES if pattern.search(line)]
            if lowered and name not in (DENY_REL, LOCAL_DENY_REL):
                outside = line
                for url in allow:
                    outside = outside.replace(url, "\x01")
                outside = outside.lower()
                rules += [rule for rule, pattern in lowered if pattern in outside]
            if rules and (name, hashlib.sha256(line.encode("utf-8", "surrogatepass")).hexdigest()) not in accepted:
                found += [(name, number, rule) for rule in rules]
    return sorted(found)


def private_excludes(root=None, ref=None):
    """Read optional exclusions from the checkout or the exact snapshot source commit."""
    root = ROOT if root is None else Path(root)
    if ref is None:
        path = root / DEV_ONLY_REL
        if not path.exists() and not path.is_symlink():
            return ()
        if path.is_symlink() or not path.is_file():
            fail("private_exclude_list", DEV_ONLY_REL)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            fail("private_exclude_unreadable", DEV_ONLY_REL)
    else:
        exists = subprocess.run(["git", "ls-tree", ref, "--", DEV_ONLY_REL], cwd=root,
                                text=True, capture_output=True, check=True).stdout
        if not exists:
            return ()
        if not exists.startswith(("100644 blob ", "100755 blob ")):
            fail("private_exclude_list", DEV_ONLY_REL)
        try:
            text = subprocess.run(["git", "show", f"{ref}:{DEV_ONLY_REL}"], cwd=root,
                                  text=True, capture_output=True, check=True).stdout
        except (OSError, UnicodeError, subprocess.CalledProcessError):
            fail("private_exclude_unreadable", DEV_ONLY_REL)
    entries = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    for entry in entries:
        if any(c.isspace() for c in entry) or "#" in entry:
            fail("private_exclude_text", DEV_ONLY_REL)
        parts = entry.removesuffix("/").split("/")
        if any(part in ("", ".", "..") for part in parts) or "\\" in entry or any(ord(c) < 32 for c in entry):
            fail("private_exclude_path", DEV_ONLY_REL)
    return tuple(entries)


def validate_private_excludes(entries, tracked):
    """Require each exclusion to cover tracked files; catch stale or mistyped exclusions."""
    for entry in entries:
        if not entry.endswith("/") and any(name.startswith(entry + "/") for name in tracked):
            fail("private_exclude_directory", DEV_ONLY_REL)
        if not excluded_files(tracked, (entry,)):
            fail("private_exclude_unused", DEV_ONLY_REL)


def edition_excludes(edition="full", root=None, ref=None):
    """Read edition exclusions from the checkout or the exact snapshot source commit."""
    if edition in (None, "full"):
        return ()
    if edition not in EDITION_LIST_REL:
        fail("edition_unknown", str(edition))
    rel = EDITION_LIST_REL[edition]
    root = ROOT if root is None else Path(root)
    if ref is None:
        path = root / rel
        if path.is_symlink() or not path.is_file():
            fail("edition_list_missing", rel)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            fail("edition_list_unreadable", rel)
    else:
        exists = subprocess.run(["git", "ls-tree", ref, "--", rel], cwd=root,
                                text=True, capture_output=True, check=True).stdout
        if not exists or not exists.startswith(("100644 blob ", "100755 blob ")):
            fail("edition_list_missing", rel)
        try:
            text = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=root,
                                  text=True, capture_output=True, check=True).stdout
        except (OSError, UnicodeError, subprocess.CalledProcessError):
            fail("edition_list_unreadable", rel)
    entries = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    for entry in entries:
        if any(c.isspace() for c in entry) or "#" in entry or any(c in "*?[" for c in entry):
            fail("edition_exclude_text", rel)
        parts = entry.removesuffix("/").split("/")
        if any(part in ("", ".", "..") for part in parts) or "\\" in entry or any(ord(c) < 32 for c in entry):
            fail("edition_exclude_path", rel)
    return tuple(entries)


def validate_edition_excludes(entries, tracked, edition="core"):
    """Reject directory entries that lack a trailing slash."""
    rel = EDITION_LIST_REL[edition]
    for entry in entries:
        if not entry.endswith("/") and any(name.startswith(entry + "/") for name in tracked):
            fail("edition_exclude_directory", rel)


def excluded_files(names, entries):
    """Match exact paths or directory prefixes, never a sibling with a similar name."""
    return {name for name in names if any(name.startswith(item) if item.endswith("/") else name == item
                                         for item in entries)}


def rule_files(tracked, rules=None):
    """Split the paths that the directory rules name into (published, excluded) sets."""
    published, excluded = set(), set()
    for directory, excludes in PUBLISH_DIRS if rules is None else rules:
        prefix = directory.rstrip("/") + "/"
        for name in tracked:
            if not name.startswith(prefix):
                continue
            rest = name[len(prefix):]
            if any(rest.startswith(item) if item.endswith("/") else rest == item for item in excludes):
                excluded.add(name)
            else:
                published.add(name)
    return published, excluded


def publish_files(tracked, rules=None, *, root=None, ref=None, edition="full"):
    """Explicit files and directory rule files, minus optional private-copy and edition exclusions."""
    entries = private_excludes(root, ref)
    if excluded_files(PUBLISH, entries):
        fail("private_excludes_explicit", DEV_ONLY_REL)
    validate_private_excludes(entries, tracked)
    edition_entries = edition_excludes(edition, root, ref)
    if edition_entries:
        validate_edition_excludes(edition_entries, tracked, edition)
    explicit = tuple(name for name in PUBLISH if name not in excluded_files(PUBLISH, edition_entries))
    published = rule_files(tracked, rules)[0]
    return explicit + tuple(sorted(published - excluded_files(published, (*entries, DEV_ONLY_REL, *edition_entries))))


def tracked_files(root=ROOT, ref=None):
    """Tracked paths of the checkout at `root` (of `ref` when given), or None without Git."""
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, text=True, capture_output=True)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != Path(root).resolve():
        return None
    command = ["git", "ls-tree", "-r", "-z", "--name-only", ref] if ref else ["git", "ls-files", "-z"]
    result = subprocess.run(command, cwd=root, text=True, capture_output=True)
    if result.returncode != 0:
        return None
    return {name for name in result.stdout.split("\0") if name}


def node_modules_guard(tracked):
    """Fail on a tracked path under a `node_modules` directory: the inventory skips those directories."""
    for name in sorted(tracked):
        if "node_modules" in name.split("/"):
            fail("tracked_in_node_modules", name)


def is_local(name):
    """A repository-relative path of LOCAL_FILES, PLUGIN_LOCAL, or APP_BUILD_LOCAL."""
    return name in LOCAL_FILES or any(name == path or (path.endswith("/") and name.startswith(path))
                                      for path in (*PLUGIN_LOCAL, *APP_BUILD_LOCAL))


def build_output_guard(tracked):
    """Fail on a tracked local file: the inventory skips those files."""
    for name in sorted(tracked):
        if is_local(name):
            fail("tracked_local_file", name)


def absent_folders(root=ROOT):
    """The folders of tree components that the kit leaves out, each with a final `/`: the package or the skill."""
    return tuple(path + "/" if not (root / path).exists() else path + "/" + item + "/"
                 for path, _, items in TREE_COMPONENTS.values() for item in tree_items(items)
                 if not (root / path / item).exists() and not (root / path / item).is_symlink())


def explicit_files(root=ROOT, files=PUBLISH):
    """Keep all explicit files unless the folder of their tree component is absent."""
    absent = absent_folders(root)
    return tuple(name for name in files if not name.startswith(absent))


def inventory_files(root):
    """Prune installed dependencies before walking their contents."""
    found = set()
    for directory, dirs, files in os.walk(root):
        relative = Path(directory).relative_to(root)
        dirs[:] = [name for name in dirs if name not in {".local", ".git", "__pycache__", "node_modules"}]
        found.update((relative / name).as_posix() for name in files if (Path(directory) / name).is_file()
                     and name not in {".git", ".local", "__pycache__", "node_modules"}
                     and not is_local((relative / name).as_posix()))
    return found


def check(root=None, files=None, edition="full"):
    root = Path(ROOT if root is None else root).resolve()
    files = PUBLISH if files is None else tuple(files)
    actual = inventory_files(root)
    tracked = tracked_files(root)
    node_modules_guard(tracked or ())
    build_output_guard(tracked or ())
    # Without Git metadata (an unpacked portable snapshot), every file counts as tracked.
    source = actual if tracked is None else tracked
    published, excluded = rule_files(source)
    entries = private_excludes(root)
    if excluded_files(files, entries):
        fail("private_excludes_explicit", DEV_ONLY_REL)
    validate_private_excludes(entries, source)
    private = excluded_files(source, (*entries, DEV_ONLY_REL))
    edition_entries = edition_excludes(edition, root)
    if edition_entries:
        validate_edition_excludes(edition_entries, source, edition)
    edition_dropped = excluded_files(source, edition_entries)
    published -= private | edition_dropped
    explicit = tuple(name for name in explicit_files(root, files) if name not in edition_dropped)
    files = [root / name for name in explicit + tuple(sorted(published))]
    if len(set(files)) != len(files):
        fail("publish_duplicates", "publish set")
    for file in files:
        if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(root):
            fail("publish_path", file.relative_to(root).as_posix())
        # A file of a directory rule can be binary; an explicit file is text.
        content = file.read_bytes().decode("utf-8", "replace" if file.relative_to(root).as_posix() in published else "strict")
        allowed = {line for path, line in PATTERN_ALLOW if path == file.relative_to(root).as_posix()}
        if file.name == ".env.example":
            names = {name for component in manifest(load(root / "config/manifest.json")).values() for name in component["env"]}
            for line in content.splitlines():
                if line and not line.startswith("#") and ("=" not in line or line.split("=", 1)[0] not in names or line.split("=", 1)[1]):
                    fail("env_example_value", file.relative_to(root).as_posix())
        elif any(pattern.search("\n".join("" if line in allowed else line for line in content.split("\n")))
                 for pattern in PATTERNS):
            fail("publish_secret_pattern", file.relative_to(root).as_posix())
    # The public reader rules. `--public` prints each finding.
    checked = [name for name in (file.relative_to(root).as_posix() for file in files) if not name.startswith(PUBLIC_PENDING)]
    for name, _, _ in public_findings(checked, root):
        fail("publish_public_reader", name)
    # A candidate release must account for every non-private tracked file.
    # Without Git metadata, compare against a reviewed explicit repository inventory.
    # Accept reviewed private-copy files when present; no exclusion list is needed in a snapshot.
    reviewed = set(explicit) | published | excluded | private | edition_dropped
    if actual != reviewed:
        # One path for each line after the finding line: a file that no list names, then a
        # reviewed file that the checkout does not hold (with the prefix `missing: `).
        fail("unreviewed_file", "\n".join(["repository inventory", *sorted(actual - reviewed),
                                           *(f"missing: {name}" for name in sorted(reviewed - actual))]))
    data = load(root / "config/manifest.json")
    manifest(data)
    for name in ("config/settings.example.json", "config/models.example.json"):
        load(root / name)
    for source, expected in render(data).items():
        path = root / source.relative_to(ROOT)
        if path.read_text(encoding="utf-8") != expected:
            fail("example_mismatch", path.relative_to(root).as_posix())
    return [file.relative_to(root).as_posix() for file in files]


def public_report(hashes=False, root=None, files=None, edition="full"):
    """Print each public reader finding of the whole publish set; return the exit code.

    A line is `<rule id>: <path>:<line>`. It holds no text of the file and no deny-list
    pattern. With `hashes`, a line is `<path><TAB><sha256>`, the form of an accepted line.
    """
    root = Path(ROOT if root is None else root).resolve()
    tracked = tracked_files(root)
    if tracked is None:
        tracked = inventory_files(root)
    names = [name for name in (publish_files(tracked, root=root, edition=edition) if files is None else files)
             if (root / name).is_file()]
    findings = public_findings(names, root)
    if hashes:
        lines = {}
        for name in sorted({name for name, _, _ in findings}):
            lines[name] = (root / name).read_bytes().decode("utf-8", "replace").split("\n")
        for name, number in sorted({(name, number) for name, number, _ in findings}):
            print(f"{name}\t{hashlib.sha256(lines[name][number - 1].encode('utf-8', 'surrogatepass')).hexdigest()}")
    else:
        for name, number, rule in findings:
            print(f"{rule}: {name}:{number}")
    local = "with" if local_deny_file(root) is not None else "without"
    if findings:
        print(f"public reader check failed: {len(findings)} findings in {len({name for name, _, _ in findings})} of "
              f"{len(names)} files, {local} a local deny list", file=sys.stderr if hashes else sys.stdout)
        return 1
    print(f"public reader check valid: {len(names)} files, {len(PUBLIC_RULES)} rules, {local} a local deny list")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="publish_check.py", description=__doc__)
    parser.add_argument("--public", action="store_true", help="print each public reader finding of the publish set")
    parser.add_argument("--hashes", action="store_true", help="print <path><TAB><sha256> lines with --public")
    parser.add_argument("--edition", choices=EDITIONS, default="full", help="edition to check (default: full)")
    args = parser.parse_args()
    if args.hashes and not args.public:
        parser.error("--hashes requires --public")
    if args.public:
        raise SystemExit(public_report(hashes=args.hashes, edition=args.edition))
    try:
        names = check(edition=args.edition)
    except (Invalid, UnicodeError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, Invalid) else "publish_text: publish set") from None
    if args.edition == "full":
        print(f"publish set valid: {len(names)} files, {len(explicit_files())} explicit (not a release approval)")
    else:
        dropped = excluded_files(PUBLISH, edition_excludes(args.edition))
        explicit_count = len([name for name in explicit_files() if name not in dropped])
        print(f"publish set valid ({args.edition}): {len(names)} files, {explicit_count} explicit "
              "(not a release approval)")

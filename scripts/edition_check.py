#!/usr/bin/env python3
"""Report what stops a tree from working without the paths of an edition list.

The list (default scripts/editions/core.txt) names the paths that leave an edition: one repository-relative
file path or directory prefix ending in / per line; blank lines and lines starting with # are ignored. The
check treats each listed path as absent and prints one line for each finding:
  listed-path-exists   a listed path is still in the tree;
  python-import        a Python import of a module of the tree resolves only to a listed path; an import inside
                       a `try` with an `except ImportError` (or ModuleNotFoundError, Exception, bare) is allowed;
  js-import            a relative JS/TS/MJS import (or a SvelteKit `$lib/` import) resolves to no kept file;
  python-unparsed      a kept Python file does not parse, so its imports were not read;
  names-removed-path   a code file (*.py, *.sh, a JS/TS/Svelte file, *.json, a Python script) names a listed
                       path: by its full path, by the distinctive base name of a removed file, by a /static/<name>
                       URL of a removed file, or by the distinctive last segment of a listed folder;
  names-harness        a kept text file (no NUL byte in its first 8192 bytes) holds a pattern of the word list
                       (default: <list>-words.txt beside the list when present); one finding per file and word pattern,
                       at its first matching line; a pattern with no unescaped uppercase letter matches without case,
                       and a pattern with an uppercase letter matches with case. The edition list, allow list and word
                       list files themselves are not scanned for names-harness.
A base name of a removed file is distinctive when no kept file has the same base name and its stem is not a
generic one (index, main, README, ...): a generic or shared name cannot be told apart from the kept file. In a
listed folder only code and style files count (CODE_SUFFIXES): its data files (fixtures, notes) carry names such
as history.jsonl that kept code also uses for other files.
A /static/<name> URL is matched for each removed file. The last segment of a listed folder is distinctive when it
is a compound name (it holds - or _), no kept path has a folder or file of that name, and it is not generic:
a plain word such as agy or chat is also the name of a harness or a feature in kept text.
Report mode is the default: the check prints the findings and a count, and exits 0. With --fail, it exits 1 when
any finding is not covered by the allow list (default: <list>-allow.txt beside the list when present) or when an
allow entry matches no finding (stale-allow), except for kinds in REPORT_ONLY_KINDS (and stale-allow entries of those
kinds), which are printed and counted without failing --fail. The target of an entry for the base name of a file in a
listed folder may name that folder: <name>@<folder>/. Such an entry is not stale only when the check runs without
--source and does not know the files of that folder (a reduced tree): the check cannot look for that name. It waits
only when <name> is a code file (CODE_SUFFIXES), the named kept file is in the files that the name scan read, and the
file holds /static/<name> as a URL, or <name> is a distinctive base name and the file holds that name as a word. Each
other entry is judged, and with --source each entry is judged. With --allow-listed, listed-path-exists is omitted only
when every entry of the list is present (a full source tree); a tree where some entries are present and others are
absent still reports each present entry. With --source <commit>, the files of removed folders are read from Git at
that commit so name and import scans still find them on a reduced tree. It exits 2 for a missing root, list, allow
file, word list or source commit, and for an invalid or unclear entry (including glob characters, a directory entry
without a trailing /, or a bad word pattern).

The files are the tracked and the untracked, not ignored files when the root is a Git work tree, else each file
under the root except .git, node_modules, build output and .local. A file that is a link to a place outside the
root is not read.
"""
import argparse
import ast
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edition_blocks  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LIST = ROOT / "scripts" / "editions" / "core.txt"
ALLOW_KINDS = {"names-removed-path", "python-import", "js-import", "names-harness"}
# Finding kinds (and their stale-allow entries) printed and counted without failing --fail.
# Phase 4 removes "names-harness" from this set to turn the word check into a gate.
REPORT_ONLY_KINDS = frozenset({"names-harness"})
TEXT_CHECK_BYTES = 8192
GLOB_CHARS = frozenset("*?[")
SKIP_DIRS = {".git", "node_modules", ".local", "__pycache__", ".svelte-kit", "build"}
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".tsx", ".jsx", ".svelte")
NAME_SUFFIXES = (".py", ".sh", ".json") + JS_SUFFIXES
# The files of a listed folder whose base names are matched: code that a kept file can load or run.
CODE_SUFFIXES = NAME_SUFFIXES + (".css",)
# Stems that many folders use: a removed file with such a name is not matched by its base name.
GENERIC_STEMS = {"index", "main", "readme", "__init__", "__main__", "package", "tsconfig", "config", "setup",
                 "utils", "util", "types", "test", "tests", "conftest", "license", "changelog", "agents",
                 "skill", "mod", "lib", "app", "server", "client", "data", "fixtures",
                 # The file and folder names of the Claude Code plugin format, which kept code also reads in other
                 # plugins (the AWS clone of scripts/kit_aws.py), and claude-code, the harness name in kept records.
                 "hooks", "marketplace", ".mcp", ".claude-plugin", "claude-code"}
RESOLVE_SUFFIXES = ("", ".ts", ".js", ".mjs", ".cjs", ".mts", ".cts", ".tsx", ".jsx", ".svelte", ".json")
# A .js specifier of TypeScript names the .ts file.
SWAP_SUFFIXES = {".js": (".ts", ".tsx"), ".mjs": (".mts",), ".cjs": (".cts",)}
GUARDS = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}
JS_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*|\bimport\s*\(\s*|\brequire\s*\(\s*)["']((?:\.{1,2}/|\$lib/)[^"'\n]+)["']""")


class ListError(Exception):
    pass


def _validate_rel_path(line, path, number):
    segments = line[:-1].split("/") if line.endswith("/") else line.split("/")
    if line.startswith("/") or "\\" in line or any(part in ("", ".", "..") for part in segments):
        raise ListError("%s:%d: not a repository-relative path: %s" % (path, number, line))
    if any(ch in GLOB_CHARS for ch in line):
        raise ListError("%s:%d: glob characters are not allowed: %s" % (path, number, line))


def read_list(path):
    """The entries of an edition list, in order. Raises ListError for a missing file or a bad entry."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        detail = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        raise ListError("cannot read the edition list %s: %s" % (path, detail)) from error
    entries = []
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        _validate_rel_path(line, path, number)
        entries.append(line)
    return entries


def read_allow(path):
    """Allow-list entries as (file, kind, target, reason). Raises ListError for a missing file or a bad entry."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        detail = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        raise ListError("cannot read the allow list %s: %s" % (path, detail)) from error
    entries = []
    seen = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        body, sep, reason = line.partition("#")
        reason = reason.strip()
        if not sep or not reason:
            raise ListError("%s:%d: allow entry requires a # reason" % (path, number))
        parts = body.split()
        if len(parts) != 3:
            raise ListError("%s:%d: allow entry must have 3 fields (file kind target): %s" % (path, number, body.strip()))
        file_path, kind, target = parts
        if file_path.endswith("/"):
            raise ListError("%s:%d: allow entry file must be a file path: %s" % (path, number, file_path))
        _validate_rel_path(file_path, path, number)
        if kind not in ALLOW_KINDS:
            raise ListError("%s:%d: unknown allow finding kind: %s" % (path, number, kind))
        key = (file_path, kind, target)
        if key in seen:
            raise ListError("%s:%d: duplicate allow entry: %s %s %s" % (path, number, file_path, kind, target))
        seen.add(key)
        entries.append((file_path, kind, target, reason))
    return entries


def default_allow_path(list_path):
    """The sibling <stem>-allow<suffix> file beside list_path when it exists, else None."""
    path = Path(list_path)
    candidate = path.with_name(f"{path.stem}-allow{path.suffix}")
    return candidate if candidate.is_file() else None


def default_words_path(list_path):
    """The sibling <stem>-words<suffix> file beside list_path when it exists, else None."""
    path = Path(list_path)
    candidate = path.with_name(f"{path.stem}-words{path.suffix}")
    return candidate if candidate.is_file() else None


def compile_word(expr, path="<words>", number=0):
    """Compile one word-list regular expression.

    A pattern with no unescaped uppercase letter matches without case; a pattern with an uppercase letter matches with
    case. Raises ListError when the expression holds whitespace or #, or is not a valid regular expression.
    """
    where = "%s:%d: " % (path, number) if number else ""
    if not expr or any(ch.isspace() for ch in expr) or "#" in expr:
        raise ListError("%sword pattern must not hold whitespace or #: %s" % (where, expr))
    unescaped = re.sub(r"\\.", "", expr)
    flags = 0 if any(ch.isupper() for ch in unescaped) else re.IGNORECASE
    try:
        return re.compile(expr, flags)
    except Exception as error:
        # Broad catch: the exception types that re.compile raises for a bad pattern vary.
        raise ListError("%sinvalid word pattern %s: %s" % (where, expr, error)) from error


def read_words(path):
    """Word-list entries as (pattern text, compiled regex) tuples. Raises ListError for a missing file or bad line."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        detail = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
        raise ListError("cannot read the word list %s: %s" % (path, detail)) from error
    entries = []
    seen = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line in seen:
            raise ListError("%s:%d: duplicate word pattern: %s" % (path, number, line))
        seen.add(line)
        entries.append((line, compile_word(line, path, number)))
    return entries


def source_tree_files(repo, commit):
    """Repository-relative POSIX paths of all blobs in `commit` from `repo`. Raises ListError on Git failure."""
    result = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--name-only", commit],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip() or "exit %d" % result.returncode
        raise ListError("cannot read source commit %s in %s: %s" % (commit, repo, detail))
    return sorted(name for name in result.stdout.decode("utf-8", "surrogateescape").split("\0") if name)


def validate_entries(root, entries, files, source_files=None):
    """Reject unclear entries: invalid paths, globs, or a directory entry without a trailing /."""
    known = set(files) | set(source_files or ())
    for number, entry in enumerate(entries, 1):
        _validate_rel_path(entry, "<list>", number)
        if not entry.endswith("/"):
            prefix = entry + "/"
            if (root / entry).is_dir() or any(name.startswith(prefix) for name in known):
                raise ListError("directory entry must end with /: %s" % entry)


def finding_targets(kind, detail):
    """The target values that an allow entry may match for a finding."""
    if kind == "names-removed-path":
        if " (by the name " in detail and detail.endswith(")"):
            entry, _, rest = detail.partition(" (by the name ")
            # The base name alone, or with its listed folder: <name>@<folder>/.
            return {rest[:-1]} | ({rest[:-1] + "@" + entry} if entry.endswith("/") else set())
        return {detail}
    if kind == "names-harness":
        return {detail}
    if kind in ("python-import", "js-import"):
        return {detail.split()[0]} if detail else set()
    return set()


def is_report_only(finding):
    """True when a finding is printed and counted without failing --fail."""
    kind, _path, _line, detail = finding
    if kind in REPORT_ONLY_KINDS:
        return True
    if kind == "stale-allow" and detail and detail.split(None, 1)[0] in REPORT_ONLY_KINDS:
        return True
    return False


def blocking_findings(findings):
    """The active findings that fail --fail (everything outside REPORT_ONLY_KINDS)."""
    return [finding for finding in findings if not is_report_only(finding)]


def waits(root, unknown, scanned, kind, a_file, target):
    """True when an unmatched names-removed-path entry <name>@<folder>/ may still match: the folder is unknown,
    <name> is a code file (CODE_SUFFIXES), the kept file a_file is in the name scan of check() (scanned, a Scanned),
    and either a_file holds /static/<name> as a URL, or <name> is a distinctive base name (distinctive_base) and
    a_file holds <name> as a word."""
    if not unknown or root is None or scanned is None or kind != "names-removed-path":
        return False
    name, sep, folder = target.partition("@")
    base = PurePosixPath(name)
    if not sep or folder not in unknown or base.name != name or not base.stem or base.suffix not in CODE_SUFFIXES:
        return False
    if a_file not in scanned.files:
        return False
    path = Path(root).resolve() / a_file
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    url_literal, url_pattern = static_url(name)
    if url_literal in text and url_pattern.search(text) is not None:
        return True
    if not distinctive_base(name, scanned.kept_bases):
        return False
    literal, pattern = word(name)
    return literal in text and pattern.search(text) is not None


def apply_allow(findings, allow_entries, unknown=None, root=None, scanned=None):
    """Split findings into (active, allowed); an allow entry that matches nothing adds a stale-allow finding.

    unknown: None, or the listed folders whose files the check does not know (unknown_folders); root: the checked
    tree; scanned: the Scanned of scan() for that tree. An unmatched names-removed-path entry with the target
    <name>@<folder>/ of such a folder is then not stale when it may still match (waits), because the check could not
    look for the name. Without scanned, no entry waits."""
    if not allow_entries:
        return list(findings), []
    used = set()
    active, allowed = [], []
    for finding in findings:
        kind, path, _line, detail = finding
        targets = finding_targets(kind, detail)
        hits = [idx for idx, (a_file, a_kind, a_target, _) in enumerate(allow_entries)
                if a_file == path and a_kind == kind and a_target in targets]
        if hits:
            used.update(hits)
            allowed.append(finding)
        else:
            active.append(finding)
    for idx, (a_file, a_kind, a_target, _) in enumerate(allow_entries):
        if idx not in used and not waits(root, unknown, scanned, a_kind, a_file, a_target):
            active.append(("stale-allow", a_file, None, "%s %s matches no finding" % (a_kind, a_target)))
    return active, allowed


def inside(root, name):
    """True when the file resolves to a place under the root: a link to a place outside it is not read."""
    try:
        return (root / name).resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def tree_files(root):
    """The repository-relative POSIX paths of the files of the tree, without links to places outside the root."""
    git = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if git.returncode == 0 and (root / ".git").exists():
        names = {name for name in git.stdout.decode("utf-8", "surrogateescape").split("\0") if name}
        return sorted(name for name in names if (root / name).is_file() and inside(root, name))
    found = []
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        base = Path(directory).relative_to(root)
        found.extend((base / name).as_posix() for name in files if inside(root, (base / name).as_posix()))
    return sorted(found)


def is_listed(name, entries):
    return any(name.startswith(entry) if entry.endswith("/") else name == entry for entry in entries)


def is_python_script(path):
    try:
        with open(path, "rb") as handle:
            first = handle.readline(200)
    except OSError:
        return False
    return first.startswith(b"#!") and b"python" in first


def module_names(files):
    """Each dotted suffix of each module and package folder of the files: a/b/c.py gives c, b.c, a.b.c, b, a.b, a."""
    names = set()
    for name in files:
        if not name.endswith(".py"):
            continue
        parts = name[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for end in range(len(parts), 0, -1):
            for start in range(end):
                names.add(".".join(parts[start:end]))
    return names


def guarded(node, parents):
    """True when the import node is in the body of a try that catches an import failure."""
    child = node
    while child in parents:
        parent = parents[child]
        if isinstance(parent, ast.Try) and child in parent.body:
            for handler in parent.handlers:
                kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
                if handler.type is None or any(isinstance(kind, ast.Name) and kind.id in GUARDS for kind in kinds):
                    return True
        child = parent
    return False


def imported_modules(node):
    """The candidate module names of an absolute import node, the most specific first, as lists."""
    if isinstance(node, ast.Import):
        return [[alias.name] for alias in node.names]
    if node.level or not node.module:
        return []
    return [["%s.%s" % (node.module, alias.name), node.module] for alias in node.names if alias.name != "*"] \
        or [[node.module]]


def relative_targets(node, name):
    """The repository-relative paths that a relative `from . import x` can name: lists of module paths."""
    base = PurePosixPath(name).parent
    for _ in range(node.level - 1):
        base = base.parent
    module = base.joinpath(*node.module.split(".")) if node.module else base
    groups = []
    for alias in node.names:
        group = [] if alias.name == "*" else [module / alias.name]
        groups.append(group + [module])
    return groups


def python_findings(root, name, kept_names, all_names, kept_files, all_files):
    try:
        tree = ast.parse((root / name).read_bytes(), filename=name)
    except (SyntaxError, ValueError, OSError) as error:
        return [("python-unparsed", name, getattr(error, "lineno", None), "the imports were not read: %s"
                 % type(error).__name__)]
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    findings = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)) or guarded(node, parents):
            continue
        if isinstance(node, ast.ImportFrom) and node.level:
            for group in relative_targets(node, name):
                for path in group:
                    paths = {str(path) + ".py", str(path / "__init__.py")}
                    if paths & kept_files or any(f.startswith(str(path) + "/") for f in kept_files):
                        break
                    if paths & all_files:
                        findings.append(("python-import", name, node.lineno, "%s (relative) resolves only to a"
                                         " listed path" % ("." * node.level + (node.module or ""))))
                        break
            continue
        missing = []
        for group in imported_modules(node):
            for module in group:
                if module in kept_names:
                    break
                if module in all_names:
                    if module not in missing:
                        missing.append(module)
                    break
        findings += [("python-import", name, node.lineno, "%s resolves only to a listed path" % module)
                     for module in missing]
    return findings


def js_targets(name, spec):
    spec = spec.split("?", 1)[0]
    if spec.startswith("$lib/"):
        parts = PurePosixPath(name).parts
        if "src" not in parts:
            return []
        index = len(parts) - 1 - parts[::-1].index("src")
        target = PurePosixPath(*parts[:index + 1], "lib", spec[len("$lib/"):])
    else:
        target = PurePosixPath(os.path.normpath(str(PurePosixPath(name).parent / spec)))
    text = target.as_posix()
    candidates = [text + suffix for suffix in RESOLVE_SUFFIXES]
    candidates += ["%s/index%s" % (text, suffix) for suffix in RESOLVE_SUFFIXES[1:]]
    for old, new in SWAP_SUFFIXES.items():
        if text.endswith(old):
            candidates += [text[:-len(old)] + suffix for suffix in new]
    return candidates


def js_findings(root, name, kept_files, entries):
    try:
        text = (root / name).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    findings = []
    for match in JS_IMPORT.finditer(text):
        spec = match.group(1)
        candidates = js_targets(name, spec)
        if not candidates or any(candidate in kept_files for candidate in candidates):
            continue
        listed = any(is_listed(candidate, entries) for candidate in candidates)
        line = text.count("\n", 0, match.start()) + 1
        findings.append(("js-import", name, line, "%s does not resolve%s" % (
            spec, " (a listed path)" if listed else "")))
    return findings


def word(text):
    """(literal, regex): the literal is a fast first test of a line, the regex the exact one."""
    return text, re.compile(r"(?<![\w.-])%s(?![\w.-])" % re.escape(text))


def static_url(name):
    """(literal, regex) for a /static/<name> URL of a removed file."""
    return "/static/" + name, re.compile(r"/static/%s(?![\w.-])" % re.escape(name))


def distinctive(stem, kept_names):
    return stem.lower() not in GENERIC_STEMS and stem not in kept_names


def distinctive_base(base, kept_bases):
    """True when the base name of a removed file is matched as a word: its stem is not generic and no kept file has
    the same base name."""
    return distinctive(PurePosixPath(base).stem, set()) and base not in kept_bases


def entry_patterns(entries, files, kept):
    """(entry, label, patterns) for each entry: its full path, plus the names that also name it (see the doc)."""
    kept_bases = {PurePosixPath(name).name for name in kept}
    kept_segments = kept_bases | {part for name in kept for part in PurePosixPath(name).parts[:-1]}
    result = []
    for entry in entries:
        path = entry.rstrip("/")
        patterns = [(None, word(path))]
        removed = [path] if not entry.endswith("/") else [
            name for name in files if name.startswith(entry) and name.endswith(CODE_SUFFIXES)]
        for base in sorted({PurePosixPath(name).name for name in removed}):
            patterns.append((base, static_url(base)))
            if distinctive_base(base, kept_bases):
                patterns.append((base, word(base)))
        last = PurePosixPath(path).name
        if entry.endswith("/") and re.search(r"[-_]", last) and distinctive(last, kept_segments):
            patterns.append((last, word(last)))
        result.append((entry, patterns))
    return result


def name_findings(root, name, patterns, kept_files):
    try:
        text = (root / name).read_text(encoding="utf-8", errors="replace")
        if PurePosixPath(name).name == "package.json":  # as the snapshot of the edition has it
            text = edition_blocks.package_files(text, name, kept_files)
    except OSError:
        return []
    lines = text.splitlines()
    findings = []
    for number, line in enumerate(lines, 1):
        for entry, forms in patterns:
            # One finding per entry and line: the full path first, else the first name that matches.
            for label, (literal, pattern) in forms:
                if literal in line and pattern.search(line):
                    findings.append(("names-removed-path", name, number,
                                     entry if label is None else "%s (by the name %s)" % (entry, label)))
                    break
    return findings


def read_text_file(path):
    """UTF-8 text of path when it is a text file (no NUL byte in the first TEXT_CHECK_BYTES bytes), else None."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:TEXT_CHECK_BYTES]:
        return None
    return raw.decode("utf-8", errors="replace")


def word_findings(root, name, words):
    """One names-harness finding per matching word pattern in a kept text file, at its first matching line."""
    text = read_text_file(root / name)
    if text is None:
        return []
    lines = text.splitlines()
    findings = []
    for expr, pattern in words:
        for number, line in enumerate(lines, 1):
            if pattern.search(line):
                findings.append(("names-harness", name, number, expr))
                break
    return findings


def _relative_if_inside(root, path):
    """Repository-relative POSIX path when path lies inside root, else None."""
    if path is None:
        return None
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return None


class Scanned(NamedTuple):
    """What the name scan of check() read: files, the kept files scanned for names; kept_bases, the base names of
    all kept files."""
    files: frozenset
    kept_bases: frozenset


def check(root, entries, *, allow_listed=False, source_files=None, words=None, skip_words=None):
    """The findings of the tree at root without the listed paths: (kind, path, line or None, detail) tuples."""
    return scan(root, entries, allow_listed=allow_listed, source_files=source_files,
                words=words, skip_words=skip_words)[0]


def scan(root, entries, *, allow_listed=False, source_files=None, words=None, skip_words=None):
    """(findings, Scanned): the findings of check() and the files that its name scan read."""
    root = Path(root).resolve()
    files = tree_files(root)
    validate_entries(root, entries, files, source_files=source_files)
    compiled_words = [(item, compile_word(item)) if isinstance(item, str) else item for item in (words or ())]
    skipped_words = set(skip_words or ())
    findings = []
    present_entries = []
    for entry in entries:
        present = [name for name in files if is_listed(name, [entry])]
        if present or (root / entry).exists():
            present_entries.append((entry, len(present)))
    all_present = bool(entries) and len(present_entries) == len(entries)
    if not (allow_listed and all_present):
        for entry, count in present_entries:
            findings.append(("listed-path-exists", entry, None, "%d file(s)" % count))
    kept = [name for name in files if not is_listed(name, entries)]
    kept_files = set(kept)
    known_files = sorted(set(files) | set(source_files or ()))
    # The modules of the list: those on disk or in the source commit, plus file entries.
    all_files = set(known_files) | {entry for entry in entries if not entry.endswith("/")}
    kept_names, all_names = module_names(kept), module_names(all_files)
    patterns = entry_patterns(entries, known_files, kept)
    scanned = set()
    for name in kept:
        path = root / name
        script = "." not in PurePosixPath(name).name and is_python_script(path)
        if name.endswith(".py") or script:
            findings += python_findings(root, name, kept_names, all_names, kept_files, all_files)
        if name.endswith(JS_SUFFIXES):
            findings += js_findings(root, name, kept_files, entries)
        if name.endswith(NAME_SUFFIXES) or script:
            findings += name_findings(root, name, patterns, kept_files)
            scanned.add(name)
        if compiled_words and name not in skipped_words:
            findings += word_findings(root, name, compiled_words)
    return findings, Scanned(frozenset(scanned), frozenset(PurePosixPath(name).name for name in kept))


def unknown_folders(root, entries, source_files=None):
    """The listed folders whose files the check does not know: those with no file in the tree, in a run without
    --source (a reduced tree). With source_files (--source), the empty set: each allow entry is judged, also for a
    folder that the source commit lacks."""
    if source_files is not None:
        return set()
    files = tree_files(Path(root).resolve())
    return {entry for entry in entries if entry.endswith("/") and not any(name.startswith(entry) for name in files)}


def summary_line(active, allowed_count, entry_count, *, fail=False, root=None, source=None):
    """One-line summary of an edition check run."""
    counts = {}
    for kind, *_ in active:
        counts[kind] = counts.get(kind, 0) + 1
    report_only_count = len(active) - len(blocking_findings(active))
    mode = "fail" if fail else "report"
    report_note = " (%d report-only)" % report_only_count if report_only_count else ""
    allowed_note = ", %d allowed" % allowed_count if allowed_count else ""
    where = " in %s" % root if root is not None else ""
    source_note = " (source %s)" % source[:7] if source else ""
    return "edition check (%s): %d finding(s)%s%s for %d list entries%s%s%s" % (
        mode, len(active), report_note, allowed_note, entry_count, where, source_note,
        "".join("; %s %d" % item for item in sorted(counts.items())))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="the tree to check (default: this checkout)")
    parser.add_argument("--list", default=str(DEFAULT_LIST), help="the edition list (default: %(default)s)")
    parser.add_argument("--allow", default=None,
                        help="the allow list (default: <list>-allow.txt beside --list when present)")
    parser.add_argument("--no-allow", action="store_true", help="ignore any default allow list")
    parser.add_argument("--words", default=None,
                        help="the harness word list (default: <list>-words.txt beside --list when present)")
    parser.add_argument("--no-words", action="store_true", help="ignore any default word list")
    parser.add_argument("--fail", action="store_true",
                        help="exit 1 when an unallowed finding or a stale allow entry exists, except report-only kinds")
    parser.add_argument("--allow-listed", action="store_true",
                        help="omit listed-path-exists only when every entry of the list is present (a full source tree)")
    parser.add_argument("--source", default=None,
                        help="Git commit whose file list supplies the files of removed folders")
    parser.add_argument("--source-repo", default=None,
                        help="Git repository for --source (default: --root if a Git checkout, else this repository)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print("edition check: no such folder: %s" % root, file=sys.stderr)
        return 2
    try:
        entries = read_list(args.list)
        default_allow = default_allow_path(args.list)
        if args.no_allow:
            allow_path = None
            allow_entries = []
        elif args.allow is not None:
            allow_path = Path(args.allow)
            allow_entries = read_allow(allow_path)
        else:
            allow_path = default_allow
            allow_entries = read_allow(allow_path) if allow_path is not None else []
        default_words = default_words_path(args.list)
        if args.no_words:
            words_path = None
            words = []
        elif args.words is not None:
            words_path = Path(args.words)
            words = read_words(words_path)
        else:
            words_path = default_words
            words = read_words(words_path) if words_path is not None else []
        skip_words = {rel for p in (args.list, allow_path, default_allow, words_path, default_words)
                      if (rel := _relative_if_inside(root, p) or _relative_if_inside(ROOT, p)) is not None}
        source_files = None
        if args.source is not None:
            source_repo = Path(args.source_repo).resolve() if args.source_repo else (
                root if (root / ".git").exists() else ROOT)
            source_files = source_tree_files(source_repo, args.source)
        findings, scanned = scan(root, entries, allow_listed=args.allow_listed, source_files=source_files,
                                 words=words, skip_words=skip_words)
        unknown = unknown_folders(root, entries, source_files)
    except ListError as error:
        print("edition check: %s" % error, file=sys.stderr)
        return 2
    active, allowed = apply_allow(findings, allow_entries, unknown, root, scanned)
    for kind, name, line, detail in active:
        print("%s %s%s %s" % (kind, name, "" if line is None else ":%d" % line, detail))
    print(summary_line(active, len(allowed), len(entries), fail=args.fail, root=root, source=args.source))
    return 1 if (args.fail and blocking_findings(active)) else 0


if __name__ == "__main__":
    sys.exit(main())

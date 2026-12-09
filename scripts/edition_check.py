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
                       URL of a removed file, or by the distinctive last segment of a listed folder.
A base name of a removed file is distinctive when no kept file has the same base name and its stem is not a
generic one (index, main, README, ...): a generic or shared name cannot be told apart from the kept file. In a
listed folder only code and style files count (CODE_SUFFIXES): its data files (fixtures, notes) carry names such
as history.jsonl that kept code also uses for other files.
A /static/<name> URL is matched for each removed file. The last segment of a listed folder is distinctive when it
is a compound name (it holds - or _), no kept path has a folder or file of that name, and it is not generic:
a plain word such as agy or chat is also the name of a harness or a feature in kept text.
Report mode is the default: the check prints the findings and a count, and exits 0. With --fail, it exits 1 when
any finding is not covered by the allow list (default: <list>-allow.txt beside the list when present) or when an
allow entry matches no finding (stale-allow). With --allow-listed, listed-path-exists is omitted only when every
entry of the list is present (a full source tree); a tree where some entries are present and others are absent
still reports each present entry. With --source <commit>, the files of removed folders are read
from Git at that commit so name and import scans still find them on a reduced tree. It exits 2 for a missing root,
list, allow file or source commit, and for an invalid or unclear entry (including glob characters or a directory
entry without a trailing /).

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

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LIST = ROOT / "scripts" / "editions" / "core.txt"
ALLOW_KINDS = {"names-removed-path", "python-import", "js-import"}
GLOB_CHARS = frozenset("*?[")
SKIP_DIRS = {".git", "node_modules", ".local", "__pycache__", ".svelte-kit", "build"}
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".tsx", ".jsx", ".svelte")
NAME_SUFFIXES = (".py", ".sh", ".json") + JS_SUFFIXES
# The files of a listed folder whose base names are matched: code that a kept file can load or run.
CODE_SUFFIXES = NAME_SUFFIXES + (".css",)
# Stems that many folders use: a removed file with such a name is not matched by its base name.
GENERIC_STEMS = {"index", "main", "readme", "__init__", "__main__", "package", "tsconfig", "config", "setup",
                 "utils", "util", "types", "test", "tests", "conftest", "license", "changelog", "agents",
                 "skill", "mod", "lib", "app", "server", "client", "data", "fixtures"}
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
            _, _, rest = detail.partition(" (by the name ")
            return {rest[:-1]}
        return {detail}
    if kind in ("python-import", "js-import"):
        return {detail.split()[0]} if detail else set()
    return set()


def apply_allow(findings, allow_entries):
    """Split findings into (active, allowed); an allow entry that matches nothing adds a stale-allow finding."""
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
        if idx not in used:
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


def distinctive(stem, kept_names):
    return stem.lower() not in GENERIC_STEMS and stem not in kept_names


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
            patterns.append((base, ("/static/" + base, re.compile(r"/static/%s(?![\w.-])" % re.escape(base)))))
            if distinctive(PurePosixPath(base).stem, set()) and base not in kept_bases:
                patterns.append((base, word(base)))
        last = PurePosixPath(path).name
        if entry.endswith("/") and re.search(r"[-_]", last) and distinctive(last, kept_segments):
            patterns.append((last, word(last)))
        result.append((entry, patterns))
    return result


def name_findings(root, name, patterns):
    try:
        lines = (root / name).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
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


def check(root, entries, *, allow_listed=False, source_files=None):
    """The findings of the tree at root without the listed paths: (kind, path, line or None, detail) tuples."""
    root = Path(root).resolve()
    files = tree_files(root)
    validate_entries(root, entries, files, source_files=source_files)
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
    for name in kept:
        path = root / name
        script = "." not in PurePosixPath(name).name and is_python_script(path)
        if name.endswith(".py") or script:
            findings += python_findings(root, name, kept_names, all_names, kept_files, all_files)
        if name.endswith(JS_SUFFIXES):
            findings += js_findings(root, name, kept_files, entries)
        if name.endswith(NAME_SUFFIXES) or script:
            findings += name_findings(root, name, patterns)
    return findings


def summary_line(active, allowed_count, entry_count, *, fail=False, root=None, source=None):
    """One-line summary of an edition check run."""
    counts = {}
    for kind, *_ in active:
        counts[kind] = counts.get(kind, 0) + 1
    mode = "fail" if fail else "report"
    allowed_note = ", %d allowed" % allowed_count if allowed_count else ""
    where = " in %s" % root if root is not None else ""
    source_note = " (source %s)" % source[:7] if source else ""
    return "edition check (%s): %d finding(s)%s for %d list entries%s%s%s" % (
        mode, len(active), allowed_note, entry_count, where, source_note,
        "".join("; %s %d" % item for item in sorted(counts.items())))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="the tree to check (default: this checkout)")
    parser.add_argument("--list", default=str(DEFAULT_LIST), help="the edition list (default: %(default)s)")
    parser.add_argument("--allow", default=None,
                        help="the allow list (default: <list>-allow.txt beside --list when present)")
    parser.add_argument("--no-allow", action="store_true", help="ignore any default allow list")
    parser.add_argument("--fail", action="store_true",
                        help="exit 1 when an unallowed finding or a stale allow entry exists")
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
        if args.no_allow:
            allow_entries = []
        elif args.allow is not None:
            allow_entries = read_allow(args.allow)
        else:
            candidate = default_allow_path(args.list)
            allow_entries = read_allow(candidate) if candidate is not None else []
        source_files = None
        if args.source is not None:
            source_repo = Path(args.source_repo).resolve() if args.source_repo else (
                root if (root / ".git").exists() else ROOT)
            source_files = source_tree_files(source_repo, args.source)
        findings = check(root, entries, allow_listed=args.allow_listed, source_files=source_files)
    except ListError as error:
        print("edition check: %s" % error, file=sys.stderr)
        return 2
    active, allowed = apply_allow(findings, allow_entries)
    for kind, name, line, detail in active:
        print("%s %s%s %s" % (kind, name, "" if line is None else ":%d" % line, detail))
    print(summary_line(active, len(allowed), len(entries), fail=args.fail, root=root, source=args.source))
    return 1 if (args.fail and active) else 0


if __name__ == "__main__":
    sys.exit(main())

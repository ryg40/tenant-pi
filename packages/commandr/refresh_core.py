#!/usr/bin/env python3
"""Replace the core copy, its tests and the source record in SOURCE.md with one commit of the source repository.

Usage: python3 -B packages/commandr/refresh_core.py <source clone> [<commit>]   (default: main)

It reads the source with `git show` only. It checks each file before the first write, so a refusal changes nothing. It
deletes no file: it refuses an unknown entry in `commandr-core/`. It refuses a target that is a symbolic link or not a
regular file. It replaces each target with a rename, so the other name of a hard link keeps the old file.
"""
import os
import pathlib
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile

PACKAGE = pathlib.Path(__file__).resolve().parent
CORE = ("classify.mjs", "cli.mjs", "core.mjs", "jsonl.mjs", "judge.mjs", "policy.md", "reader.mjs", "rules.mjs")
# `cli.mjs` loads these only for a command that the kit refuses (`REFUSED` in commandr.mjs).
LAZY = {"commandr-core/dryrun.mjs", "commandr-core/report.mjs", "commandr-core/headstart.mjs"}
TESTS = ("commandr-core.test.ts", "commandr-core-classify.test.ts")
# The kit edits of the tests: (file, pattern, new text). Each pattern must match one time.
EDITS = (
    (TESTS[0], r'(?m)^import \{ dirname, join \} from "node:path";\n', 'import { tmpdir } from "node:os";\nimport { dirname, join } from "node:path";\n'),
    (TESTS[0], r'mkdtempSync\(fileURLToPath\(new URL\("\./commandr-core-test-", import\.meta\.url\)\)\)', 'mkdtempSync(join(tmpdir(), "commandr-core-test-"))'),
    (TESTS[1], r'(?m)^import \{ replay, table \} from "\.\./commandr-core/eval\.mjs";\n', ""),
    (TESTS[1], r'(?ms)^test\("the replay counts .*?^\}\);\n\n?', ""),
    (TESTS[1], r"weekly report to [A-Z][a-z]+\.", "weekly report to the team."),
)
SOURCE_RE = r"(?s)<!-- source:start -->\n.*?<!-- source:end -->\n"


def git(repo, *args):
    run = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if run.returncode:
        sys.exit(f"refresh_core: git {args[0]} failed: {run.stderr.decode(errors='replace').strip()}")
    return run.stdout


def edit(name, text, pattern, new):
    text, count = re.subn(pattern, lambda _: new, text)
    if count != 1:
        sys.exit(f"refresh_core: {name}: a kit edit matches {count} times, not one time: {pattern}")
    return text


def check_targets(names):
    for folder in ("commandr-core", "test"):
        if (PACKAGE / folder).is_symlink() or not (PACKAGE / folder).is_dir():
            sys.exit(f"refresh_core: {folder} is not a folder of the package")
    for name in names:
        path = PACKAGE / name
        if path.is_symlink() or path.exists() and not path.is_file():
            sys.exit(f"refresh_core: {name} is a symbolic link or not a regular file")
    unknown = sorted(path.name for path in (PACKAGE / "commandr-core").iterdir() if path.name not in CORE)
    if unknown:
        sys.exit(f"refresh_core: commandr-core has entries that are not in CORE; move or delete them first: {', '.join(unknown)}")


def main():
    if len(sys.argv) not in (2, 3) or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    repo = sys.argv[1]
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", f"{(sys.argv[2:] or ['main'])[0]}^{{commit}}").decode().strip()
    files = {f"commandr-core/{name}": git(repo, "show", f"{commit}:commandr-core/{name}") for name in CORE}
    tests = {name: git(repo, "show", f"{commit}:test/{name}").decode() for name in TESTS}
    for name, pattern, new in EDITS:
        tests[name] = edit(name, tests[name], pattern, new)
    files.update({f"test/{name}": (text.rstrip("\n") + "\n").encode() for name, text in tests.items()})
    check_targets([*files, "SOURCE.md"])
    for name, data in files.items():
        # Each quoted relative path, resolved from its file, must name a file of the copy. Only a lazy import of the cli can name a LAZY module.
        for lazy, path in re.findall(r"""(\bimport\(\s*)?["'`](\.\.?/[^"'`\n]+)["'`]""", data.decode()):
            module = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
            # `normpath` drops a last `/`, `/.` or `/..`, but Node reads such a path as a folder.
            if path.endswith(("/", "/.", "/..")) or module not in files and not (lazy and module in LAZY and name == "commandr-core/cli.mjs"):
                sys.exit(f"refresh_core: {name} names {path}, which the kit leaves out")
    merged = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", commit, "main"], capture_output=True).returncode == 0
    state = ("The source repository has this commit on its `main`." if merged else
             "PROVISIONAL: the source repository has not merged this commit. Replace the copy before a release.")
    record = f"<!-- source:start -->\nThe dry-run core comes from commit `{commit}`.\n{state}\n<!-- source:end -->\n"
    source = edit("SOURCE.md", (PACKAGE / "SOURCE.md").read_bytes().decode(), SOURCE_RE, record)
    files["SOURCE.md"] = source.encode()
    # Write all files beside their targets first. A rename then replaces the name and never writes through a hard link.
    with tempfile.TemporaryDirectory(prefix=".refresh-", dir=PACKAGE) as temp:
        staged = [(pathlib.Path(temp, str(number)), PACKAGE / name) for number, name in enumerate(files)]
        for (new, target), data in zip(staged, files.values()):
            new.write_bytes(data)
            if target.exists():
                shutil.copymode(target, new)
        for new, target in staged:
            os.replace(new, target)
    print(f"{commit}: {state}")


main()

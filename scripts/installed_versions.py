#!/usr/bin/env python3
"""Print the installed version of each part of the kit and of the Herdr app on each machine. Read-only.

Usage: installed_versions.py [<machine>...]

A machine is `local` or a host name of the SSH settings. Without arguments the names come from
~/.config/herdr-skill/machines.json (or under XDG_CONFIG_HOME): {"machines": ["local", "<host>"]}.
Without that file the script reads this computer only.

The rows are the parts of the edition of this checkout: the core edition has no Claude Code and no `agy`, so there the
script starts no `agy` and reads no folder of them, also on the other machines. A machine with a core checkout answers
the full edition with "not in its edition" for these parts, and it reads nothing of them either.

The script sends itself to `python3` on each host over SSH, at the same time, and writes no file there. It asks for no
password. It runs `git`, and `--version` of the installed programs. It prints versions, commits, dates and counts
only. A host with no answer is "not reachable"; a part that cannot be read is "unknown", never a guess.
On a Mac, `python3` can be the 3.9 of Apple, so nothing in this file may need a newer one.
Two builds can carry one version number, so a program also shows the date of its file.
The exit code is 0 when each machine answered, 1 when one did not, and 2 for a wrong argument or settings file.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5")
HOST_SECONDS = 60
RUN_SECONDS = 15
HOST = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*")
VERSION = re.compile(r"\bv?(\d+\.\d+[0-9A-Za-z.+-]*)")
REPLY = "installed-versions:"
# The edition rule of the kit (EDITION_MARKERS in kit_inventory.py). The script runs alone on a host, so it imports nothing.
MARKER = "packages/tenantext/skills/herdr/scripts/harness_{}.py"
# A kit from before 21 December 2026 has no marker, so a file of the harness itself counts there. Each harness needs its own:
# the core edition held the Claude Code plugin until 20 December, and it never held `agy`.
OLD_SIGNS = {"claude": "packages/tenantext/claude-code/.claude-plugin/plugin.json", "agy": "packages/agy/package.json"}
# Each part with the harness that its edition must have.
ALL_PARTS = {"Kit checkout": None, "Claude plugin": "claude", "Pi runtime": None, "agy": "agy", "agy skills": "agy",
             "Herdr app": None, "herdr-core": None}
FULL, CORE = "full", "core"
CLAUDE_LINK = ".claude/skills/herdr"
LINKS = (".agents/skills/herdr", ".local/bin/herdr-role-set", ".local/bin/commandr")


def edition_has(root, harness):
    return any((Path(root) / sign).is_file() for sign in (MARKER.format(harness), OLD_SIGNS[harness]))


def run(*argv):
    """The output of a program, or None when it is missing, fails or is too slow. `/` keeps folder settings out."""
    try:
        done = subprocess.run(argv, cwd="/", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=RUN_SECONDS)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def program(name):
    """(path, "<version>, file of <date>") of a program on PATH."""
    path = shutil.which(name)
    if not path:
        return None, "not found on PATH"
    found = VERSION.search(run(path, "--version") or "")
    real = os.path.realpath(path)
    day = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(os.stat(real).st_mtime))
    return real, f"{found[1] if found else 'version unknown'}, file of {day}"


def kit_root(home, claude):
    """The checkout that the installed links use. The link of Claude Code comes first, and only the full edition reads it."""
    shared = first_root(home, LINKS)
    if claude and (not shared or edition_has(shared, "claude")):
        return first_root(home, (CLAUDE_LINK,)) or shared
    return shared


def first_root(home, links):
    for link in links:
        path = home / link
        if path.exists():
            root = run("git", "-C", os.path.dirname(os.path.realpath(path)), "rev-parse", "--show-toplevel")
            if root:
                return Path(root)
    return None


def checkout(root):
    if not root:
        return "no installed link into a checkout"
    git = ("git", "--no-optional-locks", "-C", str(root))
    head = run(*git, "log", "-1", "--format=%h of %cs")
    if not head:
        return "unknown"
    branch = run(*git, "branch", "--show-current") or "no branch"
    changed = run(*git, "status", "--porcelain", "--untracked-files=no")
    state = "changes unknown" if changed is None else f"{len(changed.splitlines())} changed files" if changed else "clean"
    return f"{head}, {branch}, {state}"


def plugin(home, root):
    """The versions of the Claude Code plugin in the records of its installations (the user folder and each account of
    claude-account, which can share one record), and the version in the checkout. A folder without it is named."""
    folders = [home / ".claude", *sorted((home / ".local/state/claude-accounts").glob("[0-9]*"))]
    versions, without = set(), []
    for folder in filter(Path.is_dir, folders):
        found = set()
        try:
            plugins = json.loads((folder / "plugins/installed_plugins.json").read_text())["plugins"]
            found = {str(copy["version"]) for name, rows in plugins.items() if name.startswith("tenantext@") for copy in rows}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            found = {"unknown"}
        versions |= found
        if not found:
            without.append(folder.name if folder.name == ".claude" else f"account {folder.name}")
    try:
        source = json.loads((root / OLD_SIGNS["claude"]).read_text())["version"]
    except (OSError, ValueError, KeyError, TypeError):
        source = "unknown"
    shown = " and ".join(sorted(versions)) or "not installed"
    if versions and without:
        shown += f", not installed in {', '.join(without)}"
    return f"{shown} (checkout: {source})"


def pi_runtime():
    path, version = program("pi")
    if not path:
        return version
    version = version.split(",")[0]  # `pi` is a launcher, so its date says nothing about the runtime
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            runtimes = re.findall(r"^\s*exec\s(?:.*\s)?(/\S+/share/tenant-pi/pi-[\w.-]+)/", file.read(65536), re.MULTILINE)
    except OSError:
        runtimes = []
    return f"{version}, runtime folder {os.path.basename(os.path.realpath(runtimes[-1]))}" if runtimes else version


def agy_skills(home, root):
    folder = home / ".gemini/config/skills"
    try:
        links = [path for path in folder.iterdir() if path.is_symlink()]
    except FileNotFoundError:
        return "not installed"
    except OSError:
        return "unknown"
    kit = [path for path in links if root and Path(os.path.realpath(path)).is_relative_to(root)]
    broken = sorted(path.name for path in links if not path.exists())
    return f"{len(kit)} links into the checkout, broken links: {', '.join(broken) or 'none'}"


def herdr_app():
    path, version = program("herdr-app")
    if path:
        try:
            commit = (Path(path).parent / "SOURCE-COMMIT").read_text()[:12]
        except (OSError, UnicodeError):
            commit = ""
        if re.fullmatch(r"[0-9a-f]{12}", commit):
            version += f", commit {commit}"
    return version


def edition_parts(edition):
    return tuple(part for part, harness in ALL_PARTS.items() if edition == FULL or not harness)


# On a host, the script comes from the standard input and has no checkout around it: `--reply` names the edition there.
EDITION = CORE if "__file__" in globals() and not edition_has(Path(__file__).resolve().parents[1], "claude") else FULL
PARTS = edition_parts(EDITION)


def printable(text):
    return "".join(c for c in text if c.isprintable())


def local_versions(parts=None):
    parts, home = parts or PARTS, Path.home()
    # A command over SSH gets no login shell, so the folder of the installed commands is often not on PATH.
    os.environ["PATH"] = os.pathsep.join([str(home / ".local/bin"), os.environ.get("PATH", os.defpath),
                                         "/opt/homebrew/bin", "/usr/local/bin"])
    root = kit_root(home, "Claude plugin" in parts)
    core = program("herdr-core")

    def of(harness, *readers):
        if harness == "claude" and "Claude plugin" not in parts or harness == "agy" and "agy" not in parts:
            return ()
        return tuple("not in its edition" if root and not edition_has(root, harness) else read() for read in readers)

    found = (checkout(root), *of("claude", lambda: plugin(home, root)), pi_runtime(),
             *of("agy", lambda: program("agy")[1], lambda: agy_skills(home, root)), herdr_app(),
             (core if core[0] else program("hc"))[1])
    if len(found) != len(parts):  # zip(strict=True) needs Python 3.10
        raise ValueError(f"{len(found)} versions for {len(parts)} parts")
    return {part: printable(version) for part, version in zip(parts, found)}


def remote_versions(host, source):
    """The versions of a host, or one line that says why there are none."""
    try:
        done = subprocess.run([*SSH, "--", host, f"python3 - --reply {EDITION}"], input=source, capture_output=True, text=True,
                              errors="replace", timeout=HOST_SECONDS)
    except subprocess.TimeoutExpired:
        return f"not reachable (no answer in {HOST_SECONDS} seconds)"
    except OSError as error:
        return f"not reachable (ssh: {error.strerror})"
    if done.returncode == 255:
        return "not reachable"
    replies = [line[len(REPLY):] for line in done.stdout.split("\n") if line.startswith(REPLY)]
    if done.returncode == 0 and replies:
        try:
            rows = json.loads(replies[-1])
        except ValueError:
            rows = None
        # The host runs this same script, so a complete answer has exactly these parts.
        if isinstance(rows, dict) and set(rows) == set(PARTS) and all(
                isinstance(value, str) and value.strip() and value.isprintable() for value in rows.values()):
            return {part: rows[part] for part in PARTS}
    return f"reachable, but the versions could not be read (exit {done.returncode})"


def machine_names(given):
    if given:
        names = given
    else:
        path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "herdr-skill/machines.json"
        try:
            names = json.loads(path.read_text())["machines"]
        except FileNotFoundError:
            return ["local"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            sys.exit(refuse(f"{path}: cannot read the list `machines` ({type(error).__name__})"))
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and HOST.fullmatch(n) for n in names):
        sys.exit(refuse("each machine must be `local` or a host name of the SSH settings"))
    return list(dict.fromkeys(names))


def refuse(message):
    print(f"installed_versions: {message}", file=sys.stderr)
    return 2


def main():
    parser = argparse.ArgumentParser(description="Print the installed versions on each machine. Read-only.")
    parser.add_argument("machine", nargs="*", help="`local` or a host name of the SSH settings")
    parser.add_argument("--reply", choices=(FULL, CORE), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.reply:
        print(REPLY + json.dumps(local_versions(edition_parts(args.reply))))
        return 0
    names = machine_names(args.machine)
    source = Path(__file__).read_text(encoding="utf-8")
    with ThreadPoolExecutor(len(names)) as pool:
        results = list(pool.map(lambda n: local_versions() if n == "local" else remote_versions(n, source), names))
    for name, result in zip(names, results):
        if isinstance(result, str):
            print(f"{name}: {result}\n")
            continue
        print(name)
        for part, version in result.items():
            print(f"  {part:<14} {version}")
        print()
    return 1 if any(isinstance(result, str) for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())

"""Shared command setup for install.sh, inventory and runtime checks.

Run directly to bind pi and pi-core to an existing launcher and an explicit runtime.
This mode never writes the named launcher or runs Pi.
"""
import argparse
from contextlib import ExitStack
import filecmp
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tempfile
import uuid


LAUNCHER_MARK = "# tenant-pi launcher: "
CORE_MARK = "# tenant-pi core command"
DEFAULTS = ("pi", "pi-core")
START, END = "# >>> tenant-pi default commands >>>", "# <<< tenant-pi default commands <<<"


def launcher_exec(lines):
    """Read just the final, unconditional exec, not the setup or credsync branches."""
    if len(lines) > 1 and lines[1].startswith(LAUNCHER_MARK):
        for line in lines:
            if line.startswith("exec "):
                try:
                    words = shlex.split(line)
                except ValueError:
                    break
                if len(words) == 3 and words[2] == "$@" and os.path.isabs(words[1]):
                    return words[1]
    return None


def header(path):
    try:
        with path.open("rb") as stream:
            return stream.read(16384).decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def private_bin(home):
    return home / ".local/share/tenant-pi/profile-bin"


def is_wrapper(path, home, name):
    # Resolve each directory, but check the command name before following its link.
    # A shim can point at raw Pi without making raw Pi itself a shim.
    local = (home / ".local/bin").resolve()
    shims = {(home / ".local/share/tenant-pi/shim").resolve(), private_bin(home).resolve()}
    seen = set()
    while True:
        path = path.parent.resolve(strict=True) / path.name
        if (path in seen or path.name == "pi-core" or path.name == "pi" and path.parent in shims
                or path.parent == local and (path.name in (name, "tenant-pi")
                                             or (home / ".pi/profiles" / path.name).is_dir())):
            return True
        if not path.is_symlink():
            break
        seen.add(path)
        path = path.parent / path.readlink()
    lines = header(path)
    return any(line.startswith((LAUNCHER_MARK, CORE_MARK)) for line in lines[:3])


def runtime_path(choice, home, name="", *, required=True):
    """Skip managed commands on PATH. Never use an explicit launcher as a runtime."""
    if choice == "pi":
        candidates = [Path(directory).absolute() / "pi" for directory in os.get_exec_path()]
    elif os.path.isabs(choice):
        candidates = [Path(choice)]
    else:
        raise ValueError("runtime must be pi or an absolute path")
    recorded = []
    for path in candidates:
        if any(ord(c) < 32 or ord(c) == 127 for c in str(path)):
            raise ValueError("runtime path has a control character")
        if not path.is_file() or not os.access(path, os.X_OK):
            continue
        if is_wrapper(path, home, name):
            if choice != "pi":
                if required:
                    raise ValueError("runtime must not be a profile launcher or shim: " + str(path))
                return None
            raw = launcher_exec(header(path))
            if raw:
                recorded.append(Path(raw))
            continue
        return path
    # A pinned binary can be off PATH. Never follow an exec chain back into a wrapper.
    for path in recorded:
        raw = runtime_path(str(path), home, name, required=False)
        if raw:
            return raw
    if required:
        if choice == "pi":
            raise ValueError("pi is not installed; install it separately or use --runtime with its absolute path")
        raise ValueError("runtime must be an executable file: " + choice)
    return None


def path_line(home, runtime):
    # Only these two commands outrank the runtime's Node and the caller's other tools.
    return 'export PATH=' + shlex.quote(str(private_bin(home))) + ':' + shlex.quote(str(runtime.parent)) + ':"$PATH"'


def core_text(home, runtime):
    return "\n".join(["#!/bin/sh", CORE_MARK,
                      "export PI_CODING_AGENT_DIR=" + shlex.quote(str(home / ".pi/core")),
                      'if [ -L "$PI_CODING_AGENT_DIR" ] || [ -L "$PI_CODING_AGENT_DIR/settings.json" ]; then',
                      '  echo "pi-core: refusing a linked core directory or settings file" >&2; exit 2',
                      'fi',
                      'if { [ -e "$PI_CODING_AGENT_DIR" ] && [ ! -d "$PI_CODING_AGENT_DIR" ]; } ||',
                      '   { [ -e "$PI_CODING_AGENT_DIR/settings.json" ] && [ ! -f "$PI_CODING_AGENT_DIR/settings.json" ]; }; then',
                      '  echo "pi-core: expected a core directory and a regular settings file" >&2; exit 2',
                      'fi',
                      "unset PI_CODING_AGENT_SESSION_DIR PI_SESSION_ID PI_SESSION_FILE PI_PROVIDER PI_MODEL PI_REASONING_LEVEL",
                      path_line(home, runtime), "exec " + shlex.quote(str(runtime)) + ' "$@"', ""])


def alias_line(path, *, replace=False):
    line = "alias " + path.name + "=" + shlex.quote(shlex.quote(str(path)))
    if replace:
        return line
    # Bash and Zsh: preserve definitions loaded from other files, not executables on PATH.
    return f"alias '{path.name}' >/dev/null 2>&1 || typeset -f '{path.name}' >/dev/null 2>&1 || " + line


def default_aliases(home):
    return [alias_line(home / ".local/bin" / cmd) for cmd in DEFAULTS]


def split_block(old, start, end):
    """Remove one managed block without changing line endings in the rest of the file."""
    lines = old.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == start]
    ends = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == end]
    if not starts and not ends:
        return old, None
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        raise ValueError("malformed managed alias block")
    inner = lines[starts[0] + 1:ends[0]]
    if any(line.startswith(("# >>> tenant-pi ", "# <<< tenant-pi ")) for line in inner):
        raise ValueError("malformed managed alias block")
    return "".join(lines[:starts[0]] + lines[ends[0] + 1:]), "".join(inner).splitlines()


def conflict(text, name):
    # Also scan physical lines: a backslash at the end of a comment joins nothing.
    joined = re.sub(r"\\\r?\n", "", text)
    if joined != text:
        text += "\n" + joined
    cmd = re.escape(name)
    if re.search(r"(?m)(?:^|[;\n])\s*(?:function\s+" + cmd + r"(?![\w-])|" + cmd + r"\s*\(\s*\))", text):
        return True
    for line in text.splitlines():
        try:
            tokens = list(shlex.shlex(line, posix=True, punctuation_chars=True))
        except ValueError:
            if re.search(r"\balias\b", line) and re.search(r"(?<![\w-])" + cmd + r"(?![\w-])", line):
                return True
            continue
        if "alias" in tokens and any(t.startswith(name + "=") for t in tokens[tokens.index("alias") + 1:]):
            return True
    return False


def shell_blocks(old, home, name=None, *, replace=False):
    """Build the suffix after all user statements, for both setup and inventory."""
    outside, _ = split_block(old, START, END)
    for cmd in DEFAULTS:
        if conflict(outside, cmd):
            raise ValueError("existing alias or function: " + cmd)
    block = [START, *default_aliases(home), END]
    previous = None
    clash = False
    if name:
        start, end = f"# >>> tenant-pi {name} >>>", f"# <<< tenant-pi {name} <<<"
        outside, previous = split_block(outside, start, end)
    if outside and not outside.endswith("\n"):
        outside += "\n"
    if name:
        launcher = home / ".local/bin" / name
        direct = conflict(outside, name)
        # A plain, unguarded legacy alias is not proof of approval. Bind approval of a
        # direct definition to the unchanged startup text, including multiline functions.
        mark = "# tenant-pi --replace-alias"
        if direct:
            mark += " " + hashlib.sha256(outside.encode()).hexdigest()
        approved = [mark, alias_line(launcher, replace=True)]
        clash = direct and previous != approved
        inner = approved if replace or previous == approved else [alias_line(launcher)]
        block += [start, *inner, end]
    return outside, "\n".join(block) + "\n", previous is not None, clash


def links(home, name):
    local = home / ".local/bin"
    return {local / "pi": local / name, **{private_bin(home) / cmd: local / cmd for cmd in DEFAULTS}}


def points_to(link, target):
    # Never collapse directory links, "..", repeated separators or trailing slashes.
    if not link.is_symlink():
        return False
    raw = os.readlink(link)
    return raw == str(target) or (link.parent == target.parent and raw == target.name)


def current(home, name, runtime):
    core = home / ".local/bin/pi-core"
    return (all(points_to(link, target) for link, target in links(home, name).items())
            and core.is_file() and not core.is_symlink() and os.access(core, os.X_OK)
            and header(core) == core_text(home, runtime).splitlines())


def check_isolation(home, profile):
    """Compare only metadata. Either directory or settings file can still be absent."""
    core = home / ".pi/core"
    named, standalone = profile.resolve(), core.resolve()
    if named.is_relative_to(standalone) or standalone.is_relative_to(named):
        raise ValueError("profile and ~/.pi/core must be separate directories")

    def settings_id(directory):
        path = directory / "settings.json"
        try:
            info = path.stat()  # Follow links and propagate errors such as a link loop.
        except (FileNotFoundError, NotADirectoryError):
            return path.resolve()
        return info.st_dev, info.st_ino

    if settings_id(profile) == settings_id(core):
        raise ValueError("profile and ~/.pi/core must not share settings.json")


def check_core_command(home, name):
    core = home / ".local/bin/pi-core"
    if name in DEFAULTS:
        raise ValueError("reserved command name: " + name)
    directory = home / ".pi/core"
    settings = directory / "settings.json"
    if directory.is_symlink() or settings.is_symlink():
        raise ValueError("refusing a linked core directory or settings file")
    if (directory.exists() and not directory.is_dir()) or (settings.exists() and not settings.is_file()):
        raise ValueError("expected a core directory and a regular settings file")
    other = shutil.which("pi-core")
    if other and Path(other).resolve() != core.resolve():
        raise ValueError("existing command: " + other)


def check_defaults(home, name):
    check_isolation(home, home / ".pi/profiles" / name)
    check_core_command(home, name)
    local = home / ".local/bin"
    core = local / "pi-core"
    if core.is_symlink() or core.exists() and (not core.is_file() or header(core)[1:2] != [CORE_MARK]):
        raise ValueError("refusing to replace " + str(core))
    private = private_bin(home)
    if private.is_symlink() or private.exists() and (
            not private.is_dir() or any(p.name not in DEFAULTS for p in private.iterdir())):
        raise ValueError("refusing to prepend an unrelated directory: " + str(private))
    for link, target in links(home, name).items():
        if not os.path.lexists(link) or points_to(link, target):
            continue
        # A previous default must point directly to another marked sibling launcher.
        if link == local / "pi" and link.is_symlink():
            old = local / Path(os.readlink(link)).name
            if (points_to(link, old) and not old.is_symlink() and old.is_file()
                    and header(old)[1:2] == [LAUNCHER_MARK + old.name]):
                continue
        raise ValueError("refusing to replace " + str(link))


def plan(home, name, shell, runtime, *, named=False, replace=False):
    """Validate before the profile step, then again just before the command writes."""
    launcher = home / ".local/bin" / name
    startup = home / ".bashrc" if shell == "bash" else Path(os.environ.get("ZDOTDIR") or home) / ".zshrc"
    if not startup.is_absolute():
        raise ValueError("ZDOTDIR must be absolute")
    if startup.is_symlink() or launcher.is_symlink():
        raise ValueError("refusing a symlink startup file or launcher")
    old = ""
    if startup.exists():
        with startup.open(newline="") as stream:
            old = stream.read()
    outside, block, _, clash = shell_blocks(old, home, name if named else None, replace=replace)
    check_defaults(home, name)
    if named:
        command = shutil.which(name)
        clash = (clash or command and Path(command) != launcher
                 or launcher.exists() and (not launcher.is_file() or header(launcher)[1:2] != [LAUNCHER_MARK + name]))
    elif not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ValueError("missing executable launcher: " + str(launcher))
    changes = {link: target for link, target in links(home, name).items() if not points_to(link, target)}
    changes[launcher.parent / "pi-core"] = core_text(home, runtime)
    changes[startup] = outside + block
    return startup, changes, clash, block


def matches_backup(path, backup):
    if backup is None:
        return not os.path.lexists(path)
    if backup.is_symlink():
        return path.is_symlink() and os.readlink(path) == os.readlink(backup)
    return not path.is_symlink() and filecmp.cmp(path, backup, shallow=False)


def backup_file(path):
    # A hard link captures even an in-place save after the last comparison.
    backup = path.with_name(path.name + ".backup-" + uuid.uuid4().hex)
    try:
        os.link(path, backup, follow_symlinks=False)
    except (OSError, NotImplementedError):
        if path.is_symlink():
            backup.symlink_to(os.readlink(path))
        else:
            fd, filename = tempfile.mkstemp(prefix=path.name + ".backup-", dir=path.parent)
            os.close(fd)
            backup = Path(filename)
            shutil.copy2(path, backup, follow_symlinks=False)
    return backup


def file_content(path, info):
    return os.readlink(path) if stat.S_ISLNK(info.st_mode) else path.read_bytes()


def restore_file(source, path):
    # Never replace a new save that appeared after moving the installed file aside.
    if source.is_symlink():
        path.symlink_to(os.readlink(source))
    else:
        # A copy would expose an empty file and could overwrite a concurrent save.
        os.link(source, path, follow_symlinks=False)


def rollback_file(path, backup, installed, content):
    # Identity alone cannot detect an in-place edit to a file we installed.
    try:
        unchanged = os.path.samestat(installed, path.lstat()) and file_content(path, installed) == content
    except OSError:
        unchanged = False
    note = f"; kept backup: {backup}" if backup is not None else ""
    if not unchanged:
        print(f"rollback skipped: {path} changed or unavailable{note}", file=sys.stderr)
        return

    # A writer can still save through an open file even after rollback finishes.
    fd, filename = tempfile.mkstemp(prefix=path.name + ".rollback-", dir=path.parent)
    displaced = Path(filename)
    try:
        os.replace(path, displaced)
    except OSError:
        # A writer can save to the reservation even after an empty-file check.
        print(f"rollback skipped: {path} changed or unavailable; kept reservation: {displaced}{note}", file=sys.stderr)
        return
    finally:
        os.close(fd)
    if not os.path.samestat(installed, displaced.lstat()):
        print(f"rollback skipped: {path} changed; kept it in {displaced}", file=sys.stderr)
        backup = displaced
    elif stat.S_ISLNK(installed.st_mode):
        # The private command directory can contain only the two command links.
        displaced.unlink()
    else:
        print(f"rollback moved {path} to {displaced}", file=sys.stderr)
    if backup is not None:
        try:
            restore_file(backup, path)
        except FileExistsError:
            print(f"rollback skipped: {path} changed; kept {backup}", file=sys.stderr)
        except (OSError, NotImplementedError) as error:
            print(f"rollback failed: cannot restore {path}: {error}; kept backup: {backup}", file=sys.stderr)


def apply(changes):
    """Stage on each destination filesystem. Restore prior files, links and modes on failure."""
    with ExitStack() as stack:
        staged, modes = {}, []
        for path, content in changes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            folder = stack.enter_context(tempfile.TemporaryDirectory(dir=path.parent))
            temp = Path(folder) / "new"
            snapshot = None
            if isinstance(content, Path):
                temp.symlink_to(content)
            else:
                temp.write_text(content)
                if path.name in (".bashrc", ".zshrc"):
                    temp.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o600)
                else:
                    temp.chmod(0o700)
            if os.path.lexists(path):
                old = path.lstat()
                if (not isinstance(content, Path) and stat.S_ISREG(old.st_mode)
                        and filecmp.cmp(path, temp, shallow=False)):
                    # Repair the original file in place. Never overwrite an edit made after comparison.
                    mode = temp.stat().st_mode
                    if old.st_mode != mode:
                        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                        stack.callback(os.close, fd)
                        if not os.path.samestat(old, os.fstat(fd)):
                            raise OSError("file changed during setup: " + str(path))
                        modes.append((fd, stat.S_IMODE(old.st_mode), stat.S_IMODE(mode)))
                    continue
                snapshot = Path(folder) / "before"
                shutil.copy2(path, snapshot, follow_symlinks=False)
            staged[path] = temp, snapshot
        with ExitStack() as rollback:
            for fd, old_mode, mode in modes:
                os.chmod(fd, mode)
                rollback.callback(os.chmod, fd, old_mode)
            for path, (temp, snapshot) in staged.items():
                # Record the staged inode, not a possible editor save just after the rename.
                installed = temp.lstat()
                content = file_content(temp, installed)
                if not matches_backup(path, snapshot):
                    raise OSError("file changed during setup: " + str(path))
                backup = backup_file(path) if snapshot is not None else None
                os.replace(temp, path)
                rollback.callback(rollback_file, path, backup, installed, content)
                if backup is not None:
                    print("backup: " + str(backup))
            rollback.pop_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--shell", required=True, choices=("bash", "zsh"))
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--apply", action="store_true", help="write the commands (default: preview only)")
    args = parser.parse_args()
    home = Path(os.environ.get("HOME", ""))
    if not home.is_absolute() or not args.runtime.is_absolute() or not re.fullmatch("[a-z][a-z0-9-]{0,31}", args.name):
        parser.error("use an absolute HOME and runtime and a valid profile name")
    try:
        runtime = runtime_path(str(args.runtime), home, args.name)
        startup, changes, _, block = plan(home, args.name, args.shell, runtime)
        print(f"pi: {home / '.local/bin' / args.name}\npi-core: {runtime}\nstartup: {startup}\n{block}", end="")
        if args.apply:
            apply(changes)
    except (ValueError, OSError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Detect, qualify and read Pi updates, and move the kit pin, without changing an installed profile."""
import sys

sys.dont_write_bytecode = True

import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.validate import (Invalid, absolute, fail, hint_field, in_range, link_hint, load, manifest, npm_parts,
                              parse_range)

PACKAGE = "@earendil-works/pi-coding-agent"
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?\Z")
PRINT_OUTPUT_LIMIT = 16
PI_KEYS = ("PATH", "HOME", "TMPDIR", "LANG", "PI_CODING_AGENT_DIR",
           "PI_OFFLINE", "PI_SKIP_VERSION_CHECK", "PI_TELEMETRY")
# The check of everything: the root modules and every package suite of scripts/check.py.
OFFLINE = (("check-set", ["scripts/check.py", "--all"]),)
# The packages whose tests need the Pi packages of the candidate: (step name, folder).
LINKED = (("tenantext", "tenantext"), ("openviking", "openviking-pi"))
# Bounds of the scan of the live agent directory: direct entries, entries of all levels, directory levels.
MAX_ENTRIES = 4096
MAX_TREE = 1_000_000
MAX_LEVELS = 64
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def version(value):
    if not isinstance(value, str) or len(value) > 80 or not VERSION.fullmatch(value):
        fail("exact_version", "pi-update.version")
    return value


def registry_latest(name):
    """Public npm metadata only; do not inherit proxy credentials or npm configuration."""
    try:
        url = "https://registry.npmjs.org/" + quote(name, safe="") + "/latest"
        with build_opener(ProxyHandler({})).open(url, timeout=30) as response:
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            fail("registry_response", "pi-update.registry")
        return version(json.loads(data)["version"])
    except (OSError, ValueError, KeyError, TypeError):
        fail("registry_unavailable", "pi-update.registry")


def detect(*, latest=registry_latest):
    data = load(ROOT / "config/manifest.json")
    manifest(data)
    rows = []
    for name in ["core", *sorted(set(data["components"]) - {"core"})]:
        source = data["components"][name]["source"]
        if not source or source["kind"] != "npm":
            continue
        package, pinned = npm_parts(source["spec"])
        newest = version(latest(package))
        rows.append({"component": name, "package": package, "spec": source["spec"],
                     "pinned": pinned, "latest": newest,
                     "different": pinned != newest if pinned else None})
    # An unpinned module has no old version to compare, so it cannot trigger exit 10.
    return {"action": "detect", "core": rows[0], "modules": rows[1:],
            "new": any(row["different"] is True for row in rows)}


def _kind(mode):
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISDIR(mode):
        return "dir"
    return "file" if stat.S_ISREG(mode) else "other"


def _names(fd):
    """The sorted entry names of one open directory; a directory that went away has none."""
    try:
        with os.scandir(fd) as found:
            return sorted(entry.name for entry in found)
    except FileNotFoundError:
        return []


def scan(fd, field):
    """The state of the open directory `fd`: its modification time and one row for each direct entry.

    A row has the name, kind, size and modification time of the entry, from one status call
    that follows no link. The row of a directory also has the count and the total size of the
    entries below it, and a SHA-256 digest of their paths, kinds, sizes and modification
    times, depth first and sorted. Only directories are opened, each without following a link,
    so no file content enters the state. An entry that goes away during the walk is left out.
    The caller keeps `fd`.
    """
    rows = []
    walked = 0
    stack = [(fd, iter(_names(fd)), "")]
    try:
        while stack:
            current, names, prefix = stack[-1]
            name = next(names, None)
            if name is None:
                stack.pop()
                if stack:
                    os.close(current)
                continue
            try:
                info = os.stat(name, dir_fd=current, follow_symlinks=False)
            except FileNotFoundError:
                continue
            walked += 1
            if walked > MAX_TREE or (len(stack) == 1 and len(rows) == MAX_ENTRIES):
                fail("input_too_large", field)
            kind = _kind(info.st_mode)
            size = 0 if kind == "dir" else info.st_size
            if len(stack) == 1:
                rows.append({"name": name, "kind": kind, "size": size, "mtimeNs": info.st_mtime_ns,
                             **({"entries": 0, "digest": hashlib.sha256()} if kind == "dir" else {})})
            else:
                rows[-1]["entries"] += 1
                rows[-1]["size"] += size
                line = f"{prefix + name}\x00{kind}\x00{size}\x00{info.st_mtime_ns}\n"
                rows[-1]["digest"].update(line.encode("utf-8", "surrogateescape"))
            if kind != "dir":
                continue
            if len(stack) > MAX_LEVELS:
                fail("input_too_large", field)
            try:
                child = os.open(name, DIR_FLAGS, dir_fd=current)
            except (FileNotFoundError, NotADirectoryError):
                continue  # Gone or replaced since the status call: nothing below it counts.
            try:
                stack.append((child, iter(_names(child)), "" if len(stack) == 1 else prefix + name + "/"))
            except BaseException:
                os.close(child)
                raise
    finally:
        for other, _, _ in stack[1:]:
            os.close(other)
    for row in rows:
        if row["kind"] == "dir":
            row["digest"] = row["digest"].hexdigest()
    return {"mtimeNs": os.fstat(fd).st_mtime_ns, "entries": rows}


def _dir_state(directory, field):
    """The `scan` state of one explicitly named directory, or None when it is absent.

    Every path component is opened as a real directory. No file is opened and no link is followed.
    """
    try:
        fd = os.open("/", DIR_FLAGS)
        try:
            for part in Path(directory).parts[1:]:
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
        except BaseException:
            os.close(fd)
            raise
    except FileNotFoundError:
        return None
    except NotADirectoryError as exc:
        # The directory or a directory above it is a symbolic link or is not a directory.
        fail("not_directory", field, hint=link_hint(directory, exc))
    except OSError as exc:
        fail("unreadable", field, hint=link_hint(directory, exc))
    try:
        return scan(fd, field)
    except OSError:
        fail("unreadable", field)
    finally:
        os.close(fd)


def workspace(value):
    """Create a private run directory; refuse links and protected directory overlaps."""
    absolute(value, "pi-update.workdir")
    path = Path(value)
    home = os.environ.get("HOME")
    if not home or not Path(home).is_absolute():
        fail("home_required", "pi-update.home")
    live = Path(home) / ".pi/agent"
    for parent in (path, *path.parents):
        if parent.is_symlink():
            fail("unsafe_path", "pi-update.workdir", hint=link_hint(value))
    for protected in (ROOT, live.resolve()):
        if path.is_relative_to(protected) or protected.is_relative_to(path):
            fail("protected_path", "pi-update.workdir")
    if not path.parent.is_dir():
        fail("parent_missing", "pi-update.workdir")
    path.mkdir(mode=0o700, exist_ok=True)
    if not path.is_dir() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022:
        fail("unsafe_permissions", "pi-update.workdir")
    run = Path(tempfile.mkdtemp(prefix="pi-update-", dir=path))
    for name in ("home", "tmp", "logs", "prefix", "cwd", "agent"):
        (run / name).mkdir(mode=0o700)
    return run, live


def environment(run):
    """An allow list, not a copy of the caller's environment."""
    directories = []
    for tool in ("node", "npm"):
        found = shutil.which(tool)
        if found:
            directories.append(str(Path(found).absolute().parent))
    return {"PATH": os.pathsep.join(dict.fromkeys([*directories, "/usr/bin", "/bin"])),
            "HOME": str(run / "home"), "TMPDIR": str(run / "tmp"), "LANG": "C.UTF-8",
            "PI_CODING_AGENT_DIR": str(run / "agent"),
            "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1", "PI_TELEMETRY": "0"}


def execute(command, *, cwd, env, log, timeout=600, stderr_log=None):
    """Keep output in logs and stop the process group on a timeout (Linux/POSIX)."""
    with log.open("wb") as output, (stderr_log.open("wb") if stderr_log else nullcontext(subprocess.STDOUT)) as errors:
        try:
            with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=errors,
                                  start_new_session=True) as process:
                try:
                    return process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    output.write(b"\nstep_timeout\n")
                    return 124
        except OSError:
            output.write(b"process_unavailable\n")
            return 127


class Steps:
    def __init__(self, run, env, *, runner=execute):
        self.run, self.env, self.runner = run, env, runner
        self.rows = []

    def command(self, name, command, *, cwd=None, env=None, timeout=600, expected_exit=0, stderr_log=None):
        log = self.run / "logs" / (name + ".log")
        options = {"stderr_log": stderr_log} if stderr_log else {}
        code = self.runner(command, cwd=cwd or self.run / "cwd", env=env or self.env,
                           log=log, timeout=timeout, **options)
        status = 0 if code == expected_exit else (code or 1)
        row = {"name": name, "exitCode": status, "log": str(log)}
        if expected_exit:
            row.update(processExitCode=code, expectedExitCode=expected_exit)
        if stderr_log:
            row["stderrLog"] = str(stderr_log)
        self.rows.append(row)
        return status == 0

    def record(self, name, value, code=0):
        log = self.run / "logs" / (name + ".log")
        log.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
        self.rows.append({"name": name, "exitCode": code, "log": str(log)})
        return code == 0

    def skip(self, name):
        return self.record(name, {"error": "prerequisite_failed"}, 125)


def npm_command(run, *args):
    # Different empty files avoid npm's double-config-file refusal.
    for name in ("npm-user", "npm-global"):
        (run / name).touch(mode=0o600, exist_ok=True)
    return ["npm", "--userconfig=" + str(run / "npm-user"),
            "--globalconfig=" + str(run / "npm-global"), "--cache=" + str(run / "npm-cache"),
            "--registry=https://registry.npmjs.org", "--no-audit", "--no-fund", *args]


def install(steps, requested):
    return steps.command("install", npm_command(steps.run, "install", "--ignore-scripts",
                         "--prefix", str(steps.run / "prefix"), "--", PACKAGE + "@" + requested))


def pi_wrapper(run, env):
    """scripts/check_runtime.py supplies a new empty agent directory; env -i strips even Python flags."""
    pi = run / "prefix/node_modules/.bin/pi"
    wrapper = run / "pi-isolated"
    fields = [shlex.quote(key + "=" + value) for key, value in env.items() if key != "PI_CODING_AGENT_DIR"]
    wrapper.write_text('#!/bin/sh\nexec /usr/bin/env -i ' + " ".join(fields) +
                       ' PI_CODING_AGENT_DIR="$PI_CODING_AGENT_DIR" ' + shlex.quote(str(pi)) + ' "$@"\n')
    wrapper.chmod(0o700)
    return wrapper


def link_packages(run, package):
    """Replace only copied dependencies with the packages used by the candidate Pi."""
    modules = run / "prefix/node_modules"
    target = package / "node_modules/@earendil-works"
    target.mkdir(parents=True, exist_ok=True)
    versions = {}
    for name in ("pi-coding-agent", "pi-ai", "pi-tui", "pi-agent-core"):
        source = modules / "@earendil-works/pi-coding-agent/node_modules/@earendil-works" / name
        if not source.is_dir():
            source = modules / "@earendil-works" / name
        if not source.is_dir():
            fail("dependency_missing", "pi-update.links")
        destination = target / name
        if destination.is_symlink():
            destination.unlink()
        elif destination.exists():
            shutil.rmtree(destination)
        destination.symlink_to(source, target_is_directory=True)
        versions[name] = json.loads((source / "package.json").read_text())["version"]
    return versions


def openviking_check(steps, package, env):
    """Use copied tests and the candidate resolver/loader without starting a session."""
    scope = package / "node_modules/@earendil-works"
    pi = (scope / "pi-coding-agent").resolve()
    session = pi / "dist/core/session-manager.js"
    transcript = (scope / "pi-ai").resolve() / "dist/utils/transcript.js"
    tests = sorted(package.glob("tests/*.test.mjs"))
    steps.record("openviking-test-inventory", {"tests": [test.name for test in tests]})
    if not session.is_file() or not transcript.is_file() or not tests:
        steps.record("openviking-test", {"error": "candidate_test_dependency_missing"}, 1)
    else:
        test_env = {**steps.env, "PI_SESSION_MANAGER": str(session), "PI_PI_AI_TRANSCRIPT": str(transcript)}
        steps.command("openviking-test", ["node", "--test", *map(str, tests)], cwd=package, env=test_env)
    agent = steps.run / "openviking-agent"
    agent.mkdir(mode=0o700)
    entry = str(package / "index.ts")
    (agent / "settings.json").write_text(json.dumps({"packages": [{"source": entry, "extensions": ["index.ts"],
                                                "skills": [], "prompts": [], "themes": []}]}) + "\n")
    probe = steps.run / "openviking-load.mjs"
    probe.write_text(
        'import assert from "node:assert/strict";\n'
        'import { readFileSync, writeFileSync } from "node:fs";\n'
        'import net from "node:net";\n'
        'let networkAttempts = 0;\n'
        'const deny = () => { networkAttempts++; throw new Error("network forbidden during extension load"); };\n'
        'globalThis.fetch = deny; net.Socket.prototype.connect = deny;\n'
        'const { DefaultPackageManager } = await import(' + json.dumps((pi / "dist/core/package-manager.js").as_uri()) + ');\n'
        'const { SettingsManager } = await import(' + json.dumps((pi / "dist/core/settings-manager.js").as_uri()) + ');\n'
        'const { loadExtensions } = await import(' + json.dumps((pi / "dist/core/extensions/loader.js").as_uri()) + ');\n'
        'const entry = ' + json.dumps(entry) + ';\n'
        'const cwd = process.cwd(), agentDir = process.env.PI_CODING_AGENT_DIR;\n'
        'const settingsFile = agentDir + "/settings.json";\n'
        'const settings = JSON.parse(readFileSync(settingsFile, "utf8"));\n'
        'async function resolve() {\n'
        '  const settingsManager = SettingsManager.create(cwd, agentDir, { projectTrusted: false });\n'
        '  return new DefaultPackageManager({ cwd, agentDir, settingsManager }).resolve();\n'
        '}\n'
        'const resources = await resolve();\n'
        'assert.deepEqual(resources.extensions.map(e => [e.path, e.enabled]), [[entry, true]]);\n'
        'for (const kind of ["skills", "prompts", "themes"]) {\n'
        '  assert.deepEqual(resources[kind].filter(r => r.enabled), []);\n'
        '}\n'
        'settings.packages[0].source = ' + json.dumps(str(package)) + ';\n'
        'writeFileSync(settingsFile, JSON.stringify(settings));\n'
        'assert.deepEqual((await resolve()).extensions, []);\n'
        'settings.packages[0].source = entry;\n'
        'writeFileSync(settingsFile, JSON.stringify(settings));\n'
        'const loaded = await loadExtensions(resources.extensions.map(e => e.path), cwd);\n'
        'assert.deepEqual(loaded.errors, []);\n'
        'assert.equal(loaded.extensions.length, 1);\n'
        'assert.ok(loaded.extensions[0].commands.has("viking"));\n'
        'assert.ok(loaded.extensions[0].handlers.has("before_agent_start"));\n'
        'assert.equal(networkAttempts, 0);\n'
        'console.log("OpenViking candidate resolver and factory load passed; no session started");\n')
    load_env = {**env, "PI_CODING_AGENT_DIR": str(agent)}
    steps.command("openviking-load", ["/usr/bin/env", "-i", *(key + "=" + load_env[key] for key in PI_KEYS),
                                    "node", str(probe)], timeout=90)


def computer_use_component():
    """The computer-use component of this platform: `computer-use` on Linux, `computer-use-macos` on macOS, else None."""
    if sys.platform.startswith("linux"):
        return "computer-use"
    return "computer-use-macos" if sys.platform == "darwin" else None


def computer_use_install(steps, candidate):
    """Install the pinned computer-use component of this platform into the qualify profile, as `pi install` lays it out.

    `--ignore-scripts` keeps the release download of the Linux package out of the run; the extension loads
    without its binary. The macOS package has no install script and starts its driver only on the first
    tool call, so the load requests no macOS grant. Another platform records no install.
    Returns the component ID and the installed package directory, or None.
    """
    cid = computer_use_component()
    if cid is None:
        steps.record("computer-use-install", {"platform": sys.platform, "result": "not_applicable_platform"})
        return None
    spec = load(candidate / "config/manifest.json")["components"][cid]["source"]["spec"]
    profile = steps.run / "home/.pi/profiles/qualify"
    if not steps.command("computer-use-install", npm_command(steps.run, "install", "--ignore-scripts", "--legacy-peer-deps",
                                                             "--prefix", str(profile / "npm"), "--", spec)):
        return None
    settings_path = profile / "settings.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    settings["packages"].append("npm:" + spec)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return cid, profile / "npm/node_modules" / npm_parts(spec)[0]


def profile_expected(candidate, computer_use=None):
    """The packages, extensions and skills that the profile-load step expects Pi to resolve.

    With `computer_use`, the component ID and the installed directory of that component, the set also
    holds its pinned spec and the extensions and the skills that the manifest names.
    """
    package = candidate / "packages/tenantext"
    components = load(candidate / "config/manifest.json")["components"]
    spec = components["questions"]["source"]["spec"]
    declared = json.loads((package / "package.json").read_text(encoding="utf-8"))["pi"]["extensions"]
    expected = {
        "packages": [str(package), "npm:" + spec],
        "extensions": sorted(os.path.normpath(package / item) for item in declared),
        "skills": sorted(str(path) for pattern in ("*/SKILL.md", "*/*/SKILL.md")
                         for path in (package / "skills").glob(pattern)),
    }
    if computer_use:
        cid, directory = computer_use
        resources = components[cid]["resources"]
        expected["packages"].append("npm:" + components[cid]["source"]["spec"])
        expected["extensions"] = sorted([*expected["extensions"],
                                         *(str(directory / item) for item in resources["extensions"])])
        expected["skills"] = sorted([*expected["skills"], *(str(directory / item) for item in resources["skills"])])
    return expected


def profile_check(steps, env, candidate, computer_use=None):
    """The candidate Pi resolves the profile that install.sh wrote, then loads its extensions.

    The profile must declare the tenantext package of the candidate copy and the pinned question
    package. Pi must resolve each extension of `packages/tenantext/package.json` and each skill that
    install.sh links, load each extension without an error, and send no network request. No
    session starts. The question package stays uninstalled: `PI_OFFLINE` skips a missing install.
    With `computer_use`, Pi must also resolve and load that component; see `profile_expected`.
    """
    pi = (steps.run / "prefix/node_modules/@earendil-works/pi-coding-agent").resolve()
    expected = profile_expected(candidate, computer_use)
    probe = steps.run / "profile-load.mjs"
    probe.write_text(
        'import assert from "node:assert/strict";\n'
        'import { readFileSync } from "node:fs";\n'
        'import net from "node:net";\n'
        'let networkAttempts = 0;\n'
        'const deny = () => { networkAttempts++; throw new Error("network forbidden during extension load"); };\n'
        'globalThis.fetch = deny; net.Socket.prototype.connect = deny;\n'
        'const { DefaultPackageManager } = await import(' + json.dumps((pi / "dist/core/package-manager.js").as_uri()) + ');\n'
        'const { SettingsManager } = await import(' + json.dumps((pi / "dist/core/settings-manager.js").as_uri()) + ');\n'
        'const { loadExtensions } = await import(' + json.dumps((pi / "dist/core/extensions/loader.js").as_uri()) + ');\n'
        'const expected = ' + json.dumps(expected) + ';\n'
        'const cwd = process.cwd(), agentDir = process.env.PI_CODING_AGENT_DIR;\n'
        'const settings = JSON.parse(readFileSync(agentDir + "/settings.json", "utf8"));\n'
        'assert.deepEqual(settings.packages, expected.packages);\n'
        'const settingsManager = SettingsManager.create(cwd, agentDir, { projectTrusted: false });\n'
        'const resources = await new DefaultPackageManager({ cwd, agentDir, settingsManager }).resolve();\n'
        'const enabled = kind => resources[kind].filter(r => r.enabled).map(r => r.path).sort();\n'
        'assert.deepEqual(enabled("extensions"), expected.extensions);\n'
        'assert.deepEqual(enabled("skills"), expected.skills);\n'
        'const loaded = await loadExtensions(enabled("extensions"), cwd);\n'
        'assert.deepEqual(loaded.errors, []);\n'
        'assert.equal(loaded.extensions.length, expected.extensions.length);\n'
        'assert.equal(networkAttempts, 0);\n'
        'console.log(`Installed profile: ${loaded.extensions.length} extensions loaded, '
        '${expected.skills.length} skills resolved; no session started`);\n')
    load_env = {**env, "PI_CODING_AGENT_DIR": str(steps.run / "home/.pi/profiles/qualify")}
    return steps.command("profile-load", ["/usr/bin/env", "-i", *(key + "=" + load_env[key] for key in PI_KEYS),
                                          "node", str(probe)], timeout=90)


def pin_contents(manifest_text, requested, *, accepted_range=None):
    """The manifest text with the tested pin, the core spec and the accepted range moved.

    A separate reviewed range can be supplied, including for a prerelease pin.
    Without one, a changed pin starts at its stable version and ends at the next minor.
    """
    version(requested)
    data = json.loads(manifest_text)
    previous = version(data["runtime"]["piVersion"])
    if data["components"]["core"]["source"]["spec"] != PACKAGE + "@" + previous:
        fail("source_pin", "pi-update.candidate")
    numbers = requested.split("-", 1)
    major, minor, patch = (int(part) for part in numbers[0].split("."))
    if accepted_range is None:
        accepted_range = (data["runtime"]["piAcceptedRange"] if previous == requested else
                          f">={major}.{minor}.{patch} <{major}.{minor + 1}")
    bounds = parse_range(accepted_range, "manifest.runtime.piAcceptedRange", bounded=True)
    if not in_range((major, minor, patch), bounds, len(numbers) > 1):
        fail("tested_outside_range", "manifest.runtime.piAcceptedRange")
    data["runtime"]["piVersion"] = requested
    data["runtime"]["piAcceptedRange"] = accepted_range
    data["components"]["core"]["source"]["spec"] = PACKAGE + "@" + requested
    return json.dumps(data, indent=2) + "\n"


def pin(requested, accepted_range=None):
    """Move the pin in `config/manifest.json` of this checkout; the check of the kit comes next."""
    path = ROOT / "config/manifest.json"
    text = path.read_text(encoding="utf-8")
    moved = pin_contents(text, requested, accepted_range=accepted_range)
    path.write_text(moved, encoding="utf-8")
    runtime = json.loads(moved)["runtime"]
    return {"action": "pin", "from": json.loads(text)["runtime"]["piVersion"], "to": runtime["piVersion"],
            "range": runtime["piAcceptedRange"]}


class CandidateCopyError(Exception):
    def __init__(self, error, code):
        super().__init__(error)
        self.code = code


def candidate_copy(run, requested, env):
    """Copy tracked working-tree bytes, never Git metadata or installed dependencies."""
    excluded = {".git", ".local", "node_modules", "__pycache__"}
    if (ROOT / ".git").exists():
        try:
            result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, env=env,
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        except OSError:
            raise CandidateCopyError("git_unavailable", 127) from None
        except subprocess.TimeoutExpired:
            raise CandidateCopyError("git_timeout", 124) from None
        except subprocess.SubprocessError:
            raise CandidateCopyError("git_failed", 1) from None
        if result.returncode:
            raise CandidateCopyError("git_failed", result.returncode)
        names = [Path(name) for name in os.fsdecode(result.stdout).split("\0") if name]
    else:
        # Without a Git index, copy every file outside the excluded directories.
        names = []
        for directory, dirs, files in os.walk(ROOT):
            dirs[:] = [name for name in dirs if name not in excluded]
            names.extend((Path(directory) / name).relative_to(ROOT) for name in files)
    candidate = run / "kit"
    candidate.mkdir()
    for name in names:
        if excluded.intersection(name.parts):
            continue
        source = ROOT / name
        if name.is_absolute() or ".." in name.parts or any(part.is_symlink() for part in (source, *source.parents)):
            fail("unsafe_source", "pi-update.candidate")
        destination = candidate / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    path = candidate / "config/manifest.json"
    try:
        content = pin_contents(path.read_text(encoding="utf-8"), requested)
    except Invalid as exc:
        # The step log names the rule of the refused pin, never the input text.
        raise CandidateCopyError(str(exc).split(":", 1)[0], 1) from None
    path.write_text(content, encoding="utf-8")
    return candidate


def isolation_result(before, after):
    left = {row["name"]: row for row in (before or {}).get("entries", [])}
    right = {row["name"]: row for row in (after or {}).get("entries", [])}
    return {"isolation": "unchanged" if before == after else "changed_unattributed",
            "changedEntries": sorted(name for name in left.keys() | right.keys() if left.get(name) != right.get(name))}


@contextmanager
def endpoint(*, finish_reason="stop", text="43", poll_interval=0.5):
    """A fixed chat-completion response; no body, key or prompt is logged."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.connection.settimeout(5)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.path != "/v1/chat/completions" or not 0 < length <= 1024 * 1024:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeError, OSError):
                self.send_error(400)
                return
            if not isinstance(body, dict) or body.get("model") != "sum-model" or body.get("stream") is not True:
                self.send_error(400)
                return
            calls.append(True)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in (({"role": "assistant", "content": text}, None), ({}, finish_reason)):
                chunk = {"id": "local-test", "object": "chat.completion.chunk", "created": 1,
                         "model": "sum-model", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                if finish == "length":
                    # Report the intended output limit, not a below-limit context-recovery case.
                    chunk["usage"] = {"prompt_tokens": 10, "completion_tokens": PRINT_OUTPUT_LIMIT,
                                      "total_tokens": 10 + PRINT_OUTPUT_LIMIT}
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": poll_interval}, daemon=True)
    thread.start()
    try:
        yield server.server_port, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def print_check(steps, env, profile_ready, requested):
    if not profile_ready:
        steps.skip("print-mode")
        steps.skip("print-response")
        if tuple(map(int, requested.split("-", 1)[0].split("."))) >= (1, 2, 0):
            steps.skip("print-length")
            steps.skip("print-length-response")
        return
    run = steps.run
    with endpoint() as (port, calls):
        models = {"providers": {"local-test": {"baseUrl": f"http://127.0.0.1:{port}/v1",
                   "api": "openai-completions", "apiKey": "none", "models": [{"id": "sum-model"}]}}}
        (run / "home/.pi/profiles/qualify/models.json").write_text(json.dumps(models) + "\n")
        pi_env = {**env, "PI_CODING_AGENT_DIR": str(run / "home/.pi/profiles/qualify")}
        command = ["/usr/bin/env", "-i", *(key + "=" + pi_env[key] for key in PI_KEYS),
                   str(run / "prefix/node_modules/.bin/pi"), "--no-approve", "--no-extensions",
                   "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--no-tools",
                   "--provider", "local-test", "--model", "sum-model", "-p",
                   "What is 17 plus 26? Reply with the number only."]
        passed = steps.command("print-mode", command, env=pi_env, timeout=90)
        reply = (run / "logs/print-mode.log").read_bytes()
        steps.record("print-response", {"requests": len(calls), "exactReply": reply == b"43\n"},
                     0 if passed and len(calls) == 1 and reply == b"43\n" else 1)
    if tuple(map(int, requested.split("-", 1)[0].split("."))) < (1, 2, 0):
        steps.record("print-length-response", {"contract": "not_applicable_before_1.2.0"})
        return
    with endpoint(finish_reason="length", text="partial reply") as (port, calls):
        models["providers"]["local-test"]["baseUrl"] = f"http://127.0.0.1:{port}/v1"
        models["providers"]["local-test"]["models"][0]["maxTokens"] = PRINT_OUTPUT_LIMIT
        (run / "home/.pi/profiles/qualify/models.json").write_text(json.dumps(models) + "\n")
        stderr_log = run / "logs/print-length.stderr.log"
        passed = steps.command("print-length", command, env=pi_env, timeout=90,
                               expected_exit=1, stderr_log=stderr_log)
        reply = (run / "logs/print-length.log").read_bytes()
        warning = stderr_log.read_bytes()
        result = {"requests": len(calls), "exactPartialReply": reply == b"partial reply\n",
                  "warningOnStderr": warning == b"Response was truncated: the model reached its output token limit.\n"}
        steps.record("print-length-response", result,
                     0 if passed and len(calls) == 1 and result["exactPartialReply"] and result["warningOnStderr"] else 1)


def qualify(requested, workdir, *, strict_baseline=False, runner=execute):
    version(requested)
    run, live = workspace(workdir)
    env = environment(run)
    steps = Steps(run, {**env, "PYTHONDONTWRITEBYTECODE": "1"}, runner=runner)
    before = _dir_state(str(live), "pi-update.baseline")
    steps.record("baseline-before", before)
    isolation = {"isolation": "unavailable", "changedEntries": []}
    try:
        candidate = candidate_copy(run, requested, steps.env)
        steps.record("candidate-copy", {"version": requested, "path": str(candidate)})
        installed = install(steps, requested)
        if installed:
            wrapper = pi_wrapper(run, env)
            # Check the Python that runs the qualification. The `python3` of the allow list can be older, as on macOS.
            steps.command("check-runtime", [sys.executable, "-B", str(candidate / "scripts/check_runtime.py"),
                          "--pi", str(wrapper), "--python", sys.executable], cwd=candidate, timeout=90)
        else:
            steps.skip("check-runtime")
        # The check of everything runs the suite of each package in the candidate copy, so each package
        # with a lock file gets its dependencies there first. The folder patterns are those of check.py,
        # and a nested folder such as servr/app gets the step name servr-app-install.
        linked = set()
        names = {directory: name for name, directory in LINKED}
        packages = candidate / "packages"
        folders = sorted({lock.parent.relative_to(packages).as_posix()
                          for pattern in ("*/package-lock.json", "*/*/package-lock.json")
                          for lock in packages.glob(pattern)
                          if "node_modules" not in lock.parts})
        for folder in folders:
            package = packages / folder
            name = names.get(folder, folder.replace("/", "-"))
            ready = steps.command(name + "-install", npm_command(run, "ci", "--ignore-scripts"), cwd=package)
            if folder not in names:
                continue
            if ready and installed:
                try:
                    steps.record(name + "-links", link_packages(run, package))
                    linked.add(name)
                except (OSError, ValueError, KeyError, Invalid):
                    steps.record(name + "-links", {"error": "dependency_link_failed"}, 1)
            else:
                steps.skip(name + "-links")
        for name, args in OFFLINE:
            steps.command(name, [sys.executable, "-B", *args], cwd=candidate)
        if "openviking" in linked:
            openviking_check(steps, candidate / "packages/openviking-pi", env)
        elif (candidate / "packages/openviking-pi").is_dir():
            # A kit without the package folder has no OpenViking step.
            steps.skip("openviking-test")
            steps.skip("openviking-load")
        # The install of a user: install.sh writes the core templates into a new profile directory.
        # HOME is the empty home of the run, so the script links no skill of the caller.
        written = steps.command("kit-install", ["/bin/sh", str(candidate / "install.sh"),
                                               "--new", "qualify", "--shell", "none", "--with", "none", "--yes"], cwd=candidate,
                                env={**env, "INSTALL_SKIP_PACKAGES": "1",
                                     "PATH": str(run / "prefix/node_modules/.bin") + os.pathsep + env["PATH"]})
        if written and installed:
            profile_check(steps, env, candidate, computer_use_install(steps, candidate))
        else:
            steps.skip("profile-load")
        print_check(steps, env, written and installed, requested)
    except CandidateCopyError as exc:
        steps.record("candidate-copy", {"error": str(exc)}, exc.code)
    except (OSError, ValueError, Invalid, subprocess.SubprocessError):
        steps.record("qualification", {"error": "qualification_failed"}, 1)
    finally:
        try:
            after = _dir_state(str(live), "pi-update.baseline")
            steps.record("baseline-after", after)
            isolation = isolation_result(before, after)
            steps.record("baseline-compare", {**isolation, "present": before is not None},
                         1 if strict_baseline and before != after else 0)
        except (OSError, Invalid):
            steps.record("baseline-compare", {"error": "baseline_unreadable"}, 1)
    return {"action": "qualify", "version": requested, "workdir": str(run), "steps": steps.rows,
            "passed": all(row["exitCode"] == 0 for row in steps.rows),
            "strictBaseline": strict_baseline, **isolation}


def changelog_entries(text, start, end):
    """Select (start, end] in upstream release order; refuse missing or reversed bounds."""
    headings = list(re.finditer(r"^## \[([^\]]+)\][^\n]*$", text, re.M))
    labels = [match.group(1) for match in headings]
    if start not in labels or end not in labels or labels.index(end) > labels.index(start):
        fail("notes_range", "pi-update.notes")
    breaking, other = [], []
    for index in range(labels.index(end), labels.index(start)):
        body = text[headings[index].end():headings[index + 1].start()].strip()
        sections = re.split(r"(?=^### )", body, flags=re.M)
        for section in sections:
            if not section.strip():
                continue
            row = {"version": labels[index], "text": section.strip()}
            if re.match(r"### Breaking Changes\s*(?:\n|$)", section, flags=re.I):
                breaking.append(row)
            else:
                other.append(row)
    return {"breaking": bool(breaking), "entries": breaking + other}


def notes(start, end, workdir, *, runner=execute):
    version(start)
    version(end)
    run, _ = workspace(workdir)
    steps = Steps(run, environment(run), runner=runner)
    if not install(steps, end):
        return {"action": "notes", "from": start, "to": end, "workdir": str(run),
                "passed": False, "steps": steps.rows, "error": "install_failed"}
    path = run / "prefix/node_modules" / PACKAGE / "CHANGELOG.md"
    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        fail("notes_missing", "pi-update.notes")
    result = changelog_entries(path.read_text(encoding="utf-8"), start, end)
    return {"action": "notes", "from": start, "to": end, "workdir": str(run),
            "passed": True, "steps": steps.rows, **result}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        fail("arguments", "pi-update.cli")


def main(argv=None, *, latest=registry_latest):
    parser = Parser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("detect")
    qual = actions.add_parser("qualify")
    qual.add_argument("--version", required=True)
    qual.add_argument("--workdir", required=True)
    qual.add_argument("--strict-baseline", action="store_true")
    read = actions.add_parser("notes")
    read.add_argument("--from", dest="start", required=True)
    read.add_argument("--to", dest="end", required=True)
    read.add_argument("--workdir", required=True)
    move = actions.add_parser("pin")
    move.add_argument("--version", required=True)
    move.add_argument("--range")
    try:
        args = parser.parse_args(argv)
        if args.action == "detect":
            report = detect(latest=latest)
            code = 10 if report["new"] else 0
        elif args.action == "pin":
            report, code = pin(args.version, args.range), 0
        elif args.action == "qualify":
            report = qualify(args.version, args.workdir, strict_baseline=args.strict_baseline)
            code = 0 if report["passed"] else 1
        else:
            report = notes(args.start, args.end, args.workdir)
            code = 0 if report["passed"] else 1
    except Invalid as exc:
        report, code = {"error": str(exc), **hint_field(exc)}, 2
    except (OSError, ValueError):
        report, code = {"error": "operation_failed: pi-update"}, 2
    print(json.dumps(report, sort_keys=True, ensure_ascii=True, separators=(",", ":")))
    return code


if __name__ == "__main__":
    sys.exit(main())

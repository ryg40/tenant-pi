#!/usr/bin/env python3
"""Print the standing permission of the owner: the steps that a coordinator does without a question after an approved
review (roles/coordinator.md, "The standing permission of the owner").

Usage: permissions.py
       permissions.py --push <remote>   in the repository: may the coordinator push to this remote?

It reads <XDG_CONFIG_HOME or ~/.config>/herdr-skill/permissions.json (permissions.example.json) and changes nothing.
Each key is optional:
  merge       true: merge into the integration branch
  push_to     a list of address starts of private development remotes, each with a host and a "/" at its end
  install_on  a list of machine names
A missing file, a broken file and a file with any other key or value give no permission at all.

--push checks each address that `git remote get-url --push --all` prints, by the rules for push_to. It prints
`push: permitted` (exit 0), or `push: not permitted` with the cause (exit 1). It never prints an address of Git,
because that can hold a password.
"""
import ipaddress
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from goal_carry import read_text  # noqa: E402
from model_table import _no_constant, _no_duplicates  # noqa: E402

# A URL, or the short SSH form `user@host:path`. ext:: and the other helper forms of Git can run a program: no match.
URL = re.compile(r"(ssh|git\+ssh|ssh\+git|git|https?)://([^/]*)/(.*)")
SHORT = re.compile(r"([^/:]+):([^:]*)")
USER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
HOST = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?(?:\.[A-Za-z0-9_](?:[A-Za-z0-9_-]*[A-Za-z0-9_])?)*")
PART = re.compile(r"[A-Za-z0-9._~+@,=-]+")
MACHINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def permissions_path():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-skill",
                        "permissions.json")


def _host_fault(text):
    host, port = text, None
    if text.startswith("["):
        host, end, rest = text[1:].partition("]")
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return "its host is not valid"
        if not end or (rest and not rest.startswith(":")):
            return "its host is not valid"
        port = rest[1:] if rest else None
    else:
        if ":" in text:
            host, port = text.split(":", 1)
        if not HOST.fullmatch(host):
            return "it has no valid host"
    if port is not None and not (re.fullmatch(r"[0-9]{1,5}", port) and 1 <= int(port) <= 65535):
        return "its port is not valid"
    return None


def address_fault(text):
    """Why a push address is not usable, else None. Two texts that pass name the same place when one starts with the
    other: no part goes up in the path, and no server reads an escape in another way. The cause quotes nothing."""
    if not text.isascii() or not text.isprintable() or " " in text:
        return "it holds a space, a control character or a character that is not ASCII"
    if "%" in text or "\\" in text:
        return "it holds a % escape or a backslash"
    url, short = URL.fullmatch(text), SHORT.fullmatch(text)
    if url:
        scheme, place, path = url.groups()
    elif short:
        scheme, (place, path) = "ssh", short.groups()
    else:
        return "it is no address with a scheme, a host and a path"
    user, at, host = place.rpartition("@")
    if ":" in user or "@" in user:
        return "it holds a password"
    if at and scheme.startswith("http"):
        return "it holds a user name, which can be a token"
    if at and not USER.fullmatch(user):
        return "its user name is not valid"
    fault = _host_fault(host)
    if fault:
        return fault
    parts = path[:-1].split("/") if path.endswith("/") else path.split("/")
    if (path or short) and not all(PART.fullmatch(part) and part not in (".", "..") for part in parts):
        return "its path has an empty part, a `.` or `..` part, or a character that is not permitted"
    return None


def _list(data, key):
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} is no list of texts")
    return value


def _push_to(data):
    for start in _list(data, "push_to"):
        # The "/" at the end: `ssh://host` cannot also permit `ssh://host.example.net`.
        fault = address_fault(start) or (None if start.endswith("/") else 'it does not end with "/"')
        if fault:
            raise ValueError(f"an entry of push_to is not usable: {fault}")
    return data.get("push_to", [])


def _machines(data):
    if not all(MACHINE.fullmatch(name) for name in _list(data, "install_on")):
        raise ValueError("install_on holds a text that is no machine name")
    return data.get("install_on", [])


def load(path=None):
    """(permissions, cause). `permissions` is {} unless the whole file is valid; `cause` then says why."""
    path = path or permissions_path()
    try:
        text = read_text(path)
        if text is None:
            return {}, f"no file {path}"
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
        if not isinstance(data, dict):
            raise ValueError("the file holds no JSON object")
        if set(data) - {"merge", "push_to", "install_on"}:
            raise ValueError("it has a key other than merge, push_to and install_on")
        if not isinstance(data.get("merge", False), bool):
            raise ValueError("merge is not true or false")
        found = {"merge": data.get("merge", False), "push_to": _push_to(data),
                 "install_on": _machines(data)}
    except (OSError, ValueError, RecursionError) as exc:
        return {}, f"{path} is broken: {exc}"
    found = {key: value for key, value in found.items() if value}
    return found, None if found else f"{path} names no step"


def push_fault(remote):
    """Why the push to this remote of the repository in the current folder is not permitted, else None."""
    found, cause = load()
    if not found.get("push_to"):
        return cause or "the permissions name no push"
    try:
        git = subprocess.run(["git", "remote", "get-url", "--push", "--all", "--", remote], stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return "git did not run"
    if git.returncode != 0:
        return "git gave no push address for this remote"
    addresses = git.stdout.decode("utf-8", "replace").removesuffix("\n").split("\n")
    for number, address in enumerate(addresses, 1):
        fault = address_fault(address)
        if not fault and not any(address.startswith(start) and address != start for start in found["push_to"]):
            fault = "it does not start with an entry of push_to"
        if fault:
            return f"push address {number} of {len(addresses)}: {fault}"
    return None


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--push":
        fault = push_fault(sys.argv[2])
        print(f"push: not permitted ({fault})" if fault else "push: permitted")
        return 1 if fault else 0
    if len(sys.argv) > 1:
        print(__doc__)
        return 0 if sys.argv[1:] in (["-h"], ["--help"]) else 2
    found, cause = load()
    if not found:
        print(f"permissions: none ({cause})")
        return 0
    print("permissions after an approved review:")
    if "merge" in found:
        print("- merge into the integration branch")
    for start in found.get("push_to", []):
        print(f"- push to a remote below {start}: check it with permissions.py --push <remote>")
    if "install_on" in found:
        print(f"- install on {', '.join(found['install_on'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

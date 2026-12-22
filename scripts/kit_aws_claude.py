#!/usr/bin/env python3
"""The Claude Code part of the AWS rows of install.sh: the folder marketplace, the plugins of the chosen rows, the kit
server `aws-mcp` of Claude Code, the deniedMcpServers entries and the skill link of aws-emulator.

scripts/kit_aws.py runs it for the actions `claude` and `claude-installed` and for the plan; see the ownership rules
and the order of the writes in its docstring. The core edition leaves this file out (scripts/editions/core.txt), and
kit_aws.py then has no Claude Code part.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.kit_aws import (Changed, KIT_DATA, Refusal, SERVER, backup, content, json_indent, kit_entry, plugin_of,
                             put, read_record, write_record)

CLAUDE_RECORD = "kit-aws-claude.json"
# The reads of ~/.claude/settings.json for one edit: another writer can change the file between a read and the write.
SETTINGS_TRIES = 3


def marketplace_name(clone):
    try:
        return json.loads((Path(clone) / ".claude-plugin/marketplace.json").read_text())["name"]
    except (OSError, ValueError, KeyError, TypeError):
        return "agent-toolkit-for-aws"


def claude_env():
    """Environment for `claude` plugin/MCP calls: always target live ~/.claude and ~/.claude.json."""
    return {key: value for key, value in os.environ.items() if key != "CLAUDE_CONFIG_DIR"}


def claude_json(run, *args):
    done = run(["claude", *args, "--json"], capture_output=True, text=True, env=claude_env())
    if done.returncode:
        raise RuntimeError("claude " + " ".join(args) + " --json exited " + str(done.returncode))
    try:
        found = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError("cannot parse claude " + " ".join(args) + " --json") from None
    if not isinstance(found, list):
        raise RuntimeError("claude " + " ".join(args) + " --json is not a list")
    return [one for one in found if isinstance(one, dict)]


def installed_shas(home):
    """{plugin id: {scope: gitCommitSha}} of the Claude Code plugin records: {} without the file, None when the file
    cannot be read."""
    path = Path(home) / ".claude/plugins/installed_plugins.json"
    if not path.exists():
        return {}
    try:
        plugins = json.loads(path.read_text())["plugins"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    found = {}
    for key, value in plugins.items() if isinstance(plugins, dict) else ():
        for one in value if isinstance(value, list) else ():
            if isinstance(one, dict):
                found.setdefault(key, {})[one.get("scope") or "user"] = one.get("gitCommitSha")
    return found


def owned_plugins(record):
    """{plugin id: {"scope": scope}} of the Claude Code record; the record holds this object after the call."""
    owned = record.get("plugins") if isinstance(record.get("plugins"), dict) else {}
    for plugin_id, one in list(owned.items()):
        if not isinstance(one, dict) or not isinstance(one.get("scope"), str):
            del owned[plugin_id]
    record["plugins"] = owned
    return owned


def kit_plugins_left(home, record):
    """The names of the plugins of the record that Claude Code still has in the recorded scope, or None when
    installed_plugins.json cannot be read."""
    found = installed_shas(home)
    if found is None:
        return None
    owned = record.get("plugins") if isinstance(record.get("plugins"), dict) else {}
    return sorted({plugin_id.split("@")[0] for plugin_id, one in owned.items()
                   if isinstance(one, dict) and one.get("scope") in found.get(plugin_id, {})})


def known_marketplace(home, name):
    """The source path of the marketplace `name` in the records of Claude Code, else None."""
    try:
        data = json.loads((Path(home) / ".claude/plugins/known_marketplaces.json").read_text())
        found = data[name]["source"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return found.get("path") if isinstance(found, dict) and found.get("source") == "directory" else found


def emulator_link(home, clone):
    return Path(home) / ".claude/skills/aws-emulator", Path(clone) / "plugins/aws-core/skills/aws-emulator"


def claude_record_path(home):
    return Path(home) / KIT_DATA / CLAUDE_RECORD


def read_claude_record(home):
    """The Claude Code record of the kit, or {} when it cannot be read: the reader then owns no part."""
    try:
        return read_record(claude_record_path(home))
    except Refusal:
        return {}


def plugin_entry(clone, plugin):
    """The stdio aws-mcp entry of a Claude Code plugin in the pinned clone (plugins/<plugin>/.mcp.json), else None."""
    path = Path(clone) / "plugins" / plugin / ".mcp.json"
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        raise Refusal(f"{path} is not valid JSON") from None
    entry = data.get("mcpServers", {}).get(SERVER) if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict) else None
    args = entry.get("args") if isinstance(entry, dict) else None
    if not isinstance(entry, dict) or not isinstance(entry.get("command"), str) or not isinstance(args, list) or not all(
            isinstance(one, str) for one in args):
        return None
    return entry


def denied_entries(clone, plugins):
    """The deniedMcpServers entries that turn off the aws-mcp server of each plugin: its exact command and arguments."""
    found = []
    for plugin in plugins:
        entry = plugin_entry(clone, plugin)
        if entry is not None:
            found.append({"serverCommand": [entry["command"], *entry["args"]]})
    return found


def claude_server(clone):
    """The user-scope server aws-mcp of the kit in Claude Code: the kit launcher, as in Pi."""
    entry = kit_entry(clone)
    return {"type": "stdio", "command": entry["command"], "args": entry["args"]}


def user_server(home):
    """The user-scope server aws-mcp of Claude Code (~/.claude.json), else None."""
    try:
        data = json.loads((Path(home) / ".claude.json").read_text())
        found = data["mcpServers"][SERVER]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return found


def claude_apply(home, clone, rows, selected, commit, adopt, run=subprocess.run):
    """Return False when a claude command or a check failed. Each change prints one line.

    Each step saves the record: the intent before a change, the result after it. A step that fails or raises leaves
    the record as it was saved last, with no write after the failure."""
    name = marketplace_name(clone)
    record_path = claude_record_path(home)
    record = read_record(record_path)
    saved = [json.dumps(record, sort_keys=True)]
    failed = []

    def save():
        text = json.dumps(record, sort_keys=True)
        if text != saved[0]:
            write_record(record_path, record)
            saved[0] = text

    def call(*args):
        done = run(["claude", *args], capture_output=True, text=True, env=claude_env())
        if done.returncode:
            failed.append(args)
            print("claude-aws: claude " + " ".join(args[:3]) + " exited " + str(done.returncode), file=sys.stderr)
        return done.returncode == 0

    if claude_market(run, home, clone, rows, selected, name, adopt, call):
        claude_plugins(run, home, clone, rows, selected, commit, name, adopt, call, record, failed, save)
    else:
        # No plugin step: the deny entries and the kit server stay while a plugin of the record is still installed.
        left = kit_plugins_left(home, record)
        if not claude_mcp(home, clone, left or [], record, adopt, call, save, remove=left is not None):
            failed.append(("aws-mcp",))
    claude_link(home, clone, selected, record, adopt, save)
    save()
    return not failed


def claude_market(run, home, clone, rows, selected, name, adopt, call):
    """True when the marketplace `name` is the kit clone after this step, so the plugin step can run."""
    markets = {one.get("name"): one for one in claude_json(run, "plugin", "marketplace", "list")}
    market = markets.get(name)
    if market is not None and market.get("path") != str(clone):
        if not adopt:
            print(f"kept: the Claude Code marketplace {name} of the user ({market.get('path') or market.get('source')});"
                  " --adopt-aws moves it to the kit clone")
            return False
        if not (call("plugin", "marketplace", "remove", name) and call("plugin", "marketplace", "add", str(clone))):
            return False
        print(f"claude-aws: adopts the marketplace {name}: {clone}")
    elif market is None:
        # No marketplace: no kit plugin to turn off, and aws-emulator alone needs none.
        if not any(cid in selected and plugin_of(rows[cid]) for cid in rows):
            return False
        if not call("plugin", "marketplace", "add", str(clone)):
            return False
        print(f"claude-aws: marketplace {name}: {clone}")
    return True


def claude_plugins(run, home, clone, rows, selected, commit, name, adopt, call, record, failed, save):
    """The plugins of the rows. The kit uninstalls or updates only a plugin that its record names, in the recorded
    scope. The deny entries and the kit server stay until each plugin step is confirmed."""
    listed = [one for one in claude_json(run, "plugin", "list") if isinstance(one.get("id"), str)]
    plugins = {one["id"]: one for one in listed}
    scopes = {}
    for one in listed:
        scopes.setdefault(one["id"], set()).add(one.get("scope") or "user")
    owned = owned_plugins(record)
    for plugin_id, one in list(owned.items()):
        if plugin_id not in scopes:
            # Uninstalled outside the kit: the record forgets it.
            del owned[plugin_id]
        elif one["scope"] not in scopes[plugin_id]:
            print(f"kept: the Claude Code plugin {plugin_id} is in the scope {', '.join(sorted(scopes[plugin_id]))}, not"
                  f" in the scope {one['scope']} of the kit record; it is yours now and stays")
            del owned[plugin_id]
    shas = installed_shas(home) or {}
    start = len(failed)
    plan = {}
    for cid, component in rows.items():
        plugin = plugin_of(component)
        if plugin is None:
            continue
        kit_id = plugin + "@" + name
        others = [one for one in plugins if one.split("@")[0] == plugin and one != kit_id]
        if cid not in selected:
            plan[cid] = (kit_id, "off", others)
        elif others and not adopt:
            print(f"kept: the Claude Code plugin {', '.join(others)} of the user; --adopt-aws moves it to {kit_id}")
            plan[cid] = (kit_id, "kept", others)
        elif kit_id in plugins and kit_id not in owned and not adopt:
            print(f"kept: the Claude Code plugin {kit_id} is not one that the kit installed; --adopt-aws makes it"
                  " the kit's and moves it to the pin")
            plan[cid] = (kit_id, "kept", others)
        else:
            plan[cid] = (kit_id, "on", others)
    # The aws-mcp server of each kit plugin is off before the plugin comes in, and the kit server replaces it. This
    # step only adds: the entries of the plugins that go off stay until their removal is confirmed.
    on = [cid for cid, (_, action, _) in plan.items() if action == "on"]
    names = [plugin_of(rows[cid]) for cid in on]
    added = claude_mcp(home, clone, names, record, adopt, call, save, remove=False)
    if not added:
        for cid in on:
            if plugin_entry(clone, plugin_of(rows[cid])) is not None:
                print(f"claude-aws: the aws-mcp step failed, so the kit does not install or update {plan[cid][0]}",
                      file=sys.stderr)
                failed.append(("aws-mcp",))
                plan[cid] = (plan[cid][0], "kept", plan[cid][2])
    updated = None
    managed = []
    removing = []
    for cid, (kit_id, action, others) in plan.items():
        if action == "off":
            if kit_id in owned:
                removing.append(kit_id)
                if call("plugin", "uninstall", kit_id, "--scope", owned[kit_id]["scope"]):
                    print(f"claude-aws: off: uninstalled {kit_id}")
            elif kit_id in plugins:
                print(f"kept: the Claude Code plugin {kit_id} is not one that the kit installed; it stays")
            continue
        if action != "on":
            continue
        for other in others:
            if call("plugin", "uninstall", other, "--scope", plugins[other].get("scope") or "user"):
                print(f"claude-aws: adopts {other}: uninstalled, {kit_id} replaces it")
        if kit_id not in plugins:
            # The record names the plugin before the install, so a run that stops halfway does not forget it.
            owned[kit_id] = {"scope": "user"}
            save()
            if call("plugin", "install", kit_id, "--scope", "user"):
                managed.append(kit_id)
                print(f"claude-aws: installed {kit_id}")
            continue
        if kit_id not in owned:
            owned[kit_id] = {"scope": "user" if "user" in scopes[kit_id] else sorted(scopes[kit_id])[0]}
            save()
            print(f"claude-aws: adopts {kit_id}")
        managed.append(kit_id)
        if shas.get(kit_id, {}).get(owned[kit_id]["scope"]) != commit:
            if updated is None:
                updated = call("plugin", "marketplace", "update", name)
            if updated and call("plugin", "update", kit_id, "--scope", owned[kit_id]["scope"]):
                print(f"claude-aws: updated {kit_id} to the pin {commit[:7]}")
    # Each plugin that the kit manages is at the pin in its scope after the run, and each plugin that it turns off
    # is gone from its scope, else the run fails.
    after = installed_shas(home)
    if after is None:
        failed.append(("installed_plugins.json",))
        print("claude-aws: cannot read ~/.claude/plugins/installed_plugins.json; the kit keeps its records, its"
              " deniedMcpServers entries and its server", file=sys.stderr)
        return
    for kit_id in managed:
        found = after.get(kit_id, {})
        scope = owned[kit_id]["scope"]
        if scope not in found:
            failed.append((kit_id,))
            print(f"claude-aws: {kit_id} is not installed after the run", file=sys.stderr)
        elif found[scope] != commit:
            failed.append((kit_id,))
            print(f"claude-aws: {kit_id} records commit {str(found[scope])[:7]}, not the kit pin {commit[:7]}",
                  file=sys.stderr)
    for kit_id in removing:
        if owned[kit_id]["scope"] in after.get(kit_id, {}):
            failed.append((kit_id,))
            print(f"claude-aws: {kit_id} is still installed; its deniedMcpServers entry and the kit server stay",
                  file=sys.stderr)
    # The record follows the confirmed state: a plugin that is gone from its scope leaves the record.
    for plugin_id in list(owned):
        if owned[plugin_id]["scope"] not in after.get(plugin_id, {}):
            del owned[plugin_id]
    save()
    # The kit takes out a deny entry or its server only when each plugin step is confirmed. After a failed uninstall
    # or a failed pin move, the old entries stay: the plugin that is still installed would start its own server.
    if added:
        left = sorted({plugin_id.split("@")[0] for plugin_id in owned} | set(names))
        if not claude_mcp(home, clone, left, record, adopt, call, save, remove=len(failed) == start):
            failed.append(("aws-mcp",))


def set_denied(record, denied, created):
    """The deny entries of the kit in the record, and the parts of the settings file that the kit created for them
    ("file", "key"); an empty value leaves the record."""
    for key, value in (("denied", denied), ("created", sorted(set(created)) if denied else [])):
        if value:
            record[key] = value
        else:
            record.pop(key, None)


def claude_denied(path, expected, record, save, remove):
    """The deniedMcpServers entries of the kit in ~/.claude/settings.json: add `expected`, and with `remove` take out
    a recorded entry that is not expected. Returns False when a step failed.

    The kit replaces the file only while it holds the bytes of the read. After a change by another writer, it reads
    the file again and applies its edit to the new content, at most SETTINGS_TRIES times. The record names an added
    entry before the write, and keeps a removed entry until the write is done. The kit takes out the key, or the
    file, when it created them and they are empty again."""
    recorded = record.get("denied") if isinstance(record.get("denied"), list) else []
    created = record.get("created") if isinstance(record.get("created"), list) else []
    if not expected and not recorded:
        return True
    if path.is_symlink():
        print(f"claude-aws: {path} is a symlink; the kit does not write it", file=sys.stderr)
        return False
    for _ in range(SETTINGS_TRIES):
        try:
            raw = content(path)
            data = json.loads(raw) if raw is not None else {}
        except (OSError, ValueError):
            print(f"claude-aws: {path} is not valid JSON; the kit does not write it", file=sys.stderr)
            return False
        listed = data.get("deniedMcpServers", []) if isinstance(data, dict) else None
        if not isinstance(listed, list):
            print(f"claude-aws: {path}: deniedMcpServers is not a list; the kit does not write it", file=sys.stderr)
            return False
        # An entry is the kit's while it equals a recorded one. An equal entry of the user that the kit did not
        # record stays and does not become the kit's.
        mine = [one for one in recorded if one in listed]
        drop = [one for one in mine if remove and one not in expected]
        entries = [one for one in listed if one not in drop]
        added = [one for one in expected if one not in entries]
        entries += added
        kept = [one for one in mine if one not in drop]
        if entries == listed:
            set_denied(record, kept, created)
            return True
        made = created + (["file"] if raw is None else []) + (["key"] if "deniedMcpServers" not in data else [])
        set_denied(record, mine + added, made)
        save()
        new = {**data, "deniedMcpServers": entries}
        if not entries and "key" in made:
            del new["deniedMcpServers"]
        if raw is not None:
            backup(path)
        try:
            if not new and "file" in made:
                if content(path) != raw:
                    raise Changed(str(path))
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                put(path, new, expect=raw, indent=json_indent(raw))
        except Changed:
            continue
        for one in added:
            print(f"claude-aws: deniedMcpServers entry in {path}: each server with the command of the plugin server"
                  f" stays off ({one['serverCommand'][-1]})")
        if drop:
            print(f"claude-aws: off: removes a kit deniedMcpServers entry from {path}")
        set_denied(record, kept + added, made)
        save()
        return True
    print(f"claude-aws: {path} changed after each of {SETTINGS_TRIES} reads; the kit does not write it", file=sys.stderr)
    return False


def same_server(current, wanted):
    """True when the server `current` runs the command and the arguments of `wanted`."""
    return isinstance(current, dict) and isinstance(wanted, dict) and all(
        current.get(key) == wanted.get(key) for key in ("command", "args"))


def claude_mcp(home, clone, plugins, record, adopt, call, save=lambda: None, remove=True):
    """For the kit plugins `plugins`: a deniedMcpServers entry in ~/.claude/settings.json for the aws-mcp server of
    each of them, and the user-scope server aws-mcp with the kit launcher, as in Pi. With `remove`, the kit takes out
    an entry or the server that it no longer needs, only while it equals the record; without it, the step only adds.
    Returns False when a step failed."""
    expected = denied_entries(clone, plugins)
    want = bool(expected)
    if not claude_denied(Path(home) / ".claude/settings.json", expected, record, save, remove):
        return False
    ok = True
    current = user_server(home)
    if current is None:
        record.pop("pending_server", None)
    # The kit server is the kit's while it equals the record, or after a stop between the add and the record, while
    # it runs the command of the pending record.
    mine = current is not None and (current == record.get("server") or same_server(current, record.get("pending_server")))
    entry = claude_server(clone) if want else None
    if want and current == entry and mine:
        record["server"] = current
        record.pop("pending_server", None)
    elif want and (current is None or mine or adopt):
        # The record names the kit server before Claude Code has it.
        record["pending_server"] = entry
        save()
        if current is not None and not call("mcp", "remove", "--scope", "user", SERVER):
            return False
        if call("mcp", "add-json", "--scope", "user", SERVER, json.dumps(entry)):
            record["server"] = user_server(home) or entry
            record.pop("pending_server", None)
            print(f"claude-aws: user-scope MCP server {SERVER}: the kit launcher ({entry['args'][1]})")
        else:
            ok = False
        save()
    elif want:
        print(f"kept: Claude Code has your own user-scope {SERVER} server; --adopt-aws replaces it with the kit server")
    elif not remove:
        pass
    elif mine:
        if call("mcp", "remove", "--scope", "user", SERVER):
            record.pop("server", None)
            record.pop("pending_server", None)
            save()
            print(f"claude-aws: off: removes the kit user-scope MCP server {SERVER}")
        else:
            ok = False
    else:
        record.pop("server", None)
        record.pop("pending_server", None)
    return ok


def claude_link(home, clone, selected, record, adopt, save=lambda: None):
    """aws-emulator: the plugin aws-core carries the skill; without it, a skill link of the kit."""
    link, target = emulator_link(home, clone)
    want = "aws-emulator" in selected and "aws-core" not in selected
    expected = {"path": str(link), "target": str(target)}
    exact = link.is_symlink() and os.readlink(link) == str(target)
    mine = exact and record.get("link") == expected
    if want and mine:
        return
    if want and (link.exists() or link.is_symlink()):
        if exact and adopt:
            record["link"] = expected
            print(f"claude-aws: adopts the link {link}")
        else:
            print(f"kept: {link} is not a link of the kit" + ("; --adopt-aws makes it the kit's" if exact else ""))
    elif want:
        # The record names the link before it exists.
        record["link"] = expected
        save()
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        print(f"claude-aws: link {link}")
    elif mine:
        link.unlink()
        record.pop("link", None)
        print(f"claude-aws: off: removes the link {link}")
    else:
        record.pop("link", None)


def claude_installed(home):
    """True when the Claude Code record of the kit names a part: the claude step has something to keep or remove."""
    record = read_claude_record(home)
    return any(record.get(key) for key in ("plugins", "server", "pending_server", "denied", "link"))


def plan_lines(home, rows, selected, claude):
    """The plan lines of the Claude Code part: none without ~/.claude or a claude command."""
    if not ((Path(home) / ".claude").is_dir() and shutil.which("claude")):
        return []
    plugins = [plugin_of(rows[cid]) or cid for cid in selected]
    if claude:
        lines = ["Claude Code AWS plugins: " + (", ".join(plugins) or "none") + " (chosen; the run removes the"
                 " kit parts of the rows that are off)"]
        if "aws-core" in selected:
            lines.append(f"Claude Code: the kit server {SERVER} (the kit launcher, unsigned by default) and a"
                         " deniedMcpServers entry that turns off the server of the plugin aws-core, and also each"
                         " server of yours with the same command")
        return lines
    if selected:
        return ["Claude Code AWS plugins: " + ", ".join(plugins) + " (not chosen; --claude-aws or a yes in a terminal is the yes)"]
    if claude_installed(home):
        return ["Claude Code AWS plugins: the kit parts stay; --claude-aws removes those of the rows that are off"]
    return []
